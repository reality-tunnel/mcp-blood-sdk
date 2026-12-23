// The bench server on the official Go SDK.
package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"strconv"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type args struct {
	A   int64  `json:"a"`
	B   int64  `json:"b"`
	Pad string `json:"pad,omitempty"`
}

func main() {
	s := mcp.NewServer(&mcp.Implementation{Name: "bench", Version: "1.0.0"}, nil)
	add := func(ctx context.Context, _ *mcp.CallToolRequest, a args) (*mcp.CallToolResult, any, error) {
		return &mcp.CallToolResult{Content: []mcp.Content{&mcp.TextContent{Text: strconv.FormatInt(a.A+a.B, 10)}}}, nil, nil
	}
	mcp.AddTool(s, &mcp.Tool{Name: "add", Description: "Adds two integers"}, add)
	mcp.AddTool(s, &mcp.Tool{Name: "wait", Description: "Waits 100 ms, then adds"}, func(ctx context.Context, r *mcp.CallToolRequest, a args) (*mcp.CallToolResult, any, error) {
		time.Sleep(100 * time.Millisecond)
		return add(ctx, r, a)
	})
	h := mcp.NewStreamableHTTPHandler(func(*http.Request) *mcp.Server { return s }, &mcp.StreamableHTTPOptions{Stateless: true, JSONResponse: true})
	http.Handle("/mcp", h)
	log.Fatal(http.ListenAndServe("127.0.0.1:"+os.Args[1], nil))
}
