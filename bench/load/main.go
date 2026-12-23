// Load for the bench servers: keep-alive connections that each send one request at a time.
// Prints one JSON line. Every answer is checked.
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const meta = `"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientInfo":{"name":"load","version":"1"},"io.modelcontextprotocol/clientCapabilities":{}}`

var pad string

func request(addr, tool string, a int) string {
	body := fmt.Sprintf(`{"jsonrpc":"2.0","id":%d,"method":"tools/call","params":{"name":"%s","arguments":{"a":%d,"b":1%s},%s}}`, a, tool, a, pad, meta)
	return fmt.Sprintf("POST /mcp HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nMCP-Protocol-Version: 2026-07-28\r\nMcp-Method: tools/call\r\nMcp-Name: %s\r\nContent-Length: %d\r\n\r\n%s", addr, tool, len(body), body)
}

func main() {
	addr := flag.String("addr", "127.0.0.1:3000", "")
	conns := flag.Int("c", 64, "busy connections")
	idle := flag.Int("idle", 0, "connections that send one request and then stay open")
	secs := flag.Float64("s", 5, "seconds to measure")
	warm := flag.Float64("warm", 1, "seconds to run before measuring")
	tool := flag.String("tool", "add", "")
	size := flag.Int("pad", 0, "extra bytes of arguments")
	upstream := flag.String("upstream", "", "instead of sending load, answer every request on this address after 100 ms")
	flag.Parse()
	if *upstream != "" {
		panic(http.ListenAndServe(*upstream, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			time.Sleep(100 * time.Millisecond)
			io.WriteString(w, `{"ok":true}`)
		})))
	}
	if *size > 0 {
		pad = `,"pad":"` + strings.Repeat("lorem \\n ipsum é ", *size/18) + `"`
	}

	var errs, idleOK atomic.Int64
	var first atomic.Value
	fail := func(e string) { errs.Add(1); first.CompareAndSwap(nil, e) }
	ask := func(c net.Conn, r *bufio.Reader, a int) bool {
		c.SetDeadline(time.Now().Add(15 * time.Second))
		if _, err := io.WriteString(c, request(*addr, *tool, a)); err != nil {
			fail(err.Error())
			return false
		}
		resp, err := http.ReadResponse(r, nil)
		if err != nil {
			fail(err.Error())
			return false
		}
		b, err := io.ReadAll(resp.Body)
		resp.Body.Close()
		if err != nil || resp.StatusCode != 200 || !strings.Contains(string(b), fmt.Sprintf(`"text":"%d"`, a+1)) || !strings.Contains(string(b), fmt.Sprintf(`"id":%d`, a)) {
			fail(fmt.Sprintf("%d %.120s", resp.StatusCode, b))
			return false
		}
		return true
	}

	gate := make(chan struct{}, 64)
	var ready sync.WaitGroup
	held := make([]net.Conn, *idle)
	for i := range held {
		ready.Add(1)
		gate <- struct{}{}
		go func() {
			defer ready.Done()
			defer func() { <-gate }()
			c, err := net.DialTimeout("tcp", *addr, 5*time.Second)
			if err != nil {
				fail(err.Error())
				return
			}
			held[i] = c
			if ask(c, bufio.NewReader(c), i) {
				idleOK.Add(1)
			}
		}()
	}
	ready.Wait()

	start := time.Now().Add(time.Duration(*warm * float64(time.Second)))
	end := start.Add(time.Duration(*secs * float64(time.Second)))
	all := make([][]float64, *conns)
	var wg sync.WaitGroup
	for i := range all {
		wg.Add(1)
		go func() {
			defer wg.Done()
			var c net.Conn
			var r *bufio.Reader
			for n := i * 1000000; time.Now().Before(end); n++ {
				if c == nil {
					var err error
					if c, err = net.DialTimeout("tcp", *addr, 5*time.Second); err != nil {
						fail(err.Error())
						time.Sleep(10 * time.Millisecond)
						continue
					}
					r = bufio.NewReader(c)
				}
				t := time.Now()
				if !ask(c, r, n) {
					c.Close()
					c = nil
					continue
				}
				if t.After(start) {
					all[i] = append(all[i], float64(time.Since(t).Microseconds())/1000)
				}
			}
			if c != nil {
				c.Close()
			}
		}()
	}
	wg.Wait()
	var l []float64
	for _, x := range all {
		l = append(l, x...)
	}
	sort.Float64s(l)
	at := func(q float64) float64 {
		if len(l) == 0 {
			return -1
		}
		return l[int(q*float64(len(l)-1))]
	}
	e, _ := first.Load().(string)
	json.NewEncoder(os.Stdout).Encode(map[string]any{
		"rps": int(float64(len(l)) / *secs), "p50": at(.5), "p99": at(.99), "max": at(1), "errors": errs.Load(), "error": e, "idle": idleOK.Load(),
	})
}
