# crashcheck

Write down what your program stores, and this tries what happens to it when the power goes, when it is killed, and when the disk fails or is full: before and after every single write, sync and rename. A small store gets through about 1,500 of these worlds a second on one core, and `kv` through about 400. Every failure has a name and happens again when you ask for it.

It replaces the whole machine under your program, dependencies included. Nothing in your program changes, as long as it is written in Blood and has no C in it.

## Five minutes

1. Copy `crashcheck/` and `template/` into a directory, with this `workspace.blood` beside them:

   ```blood
   Workspace {
       members: ["crashcheck", "template"]
   }
   ```

2. Run `blood test notes --engine native`. It fails: the template empties its file before it writes the new list. The report starts with the shortest history:

   ```
   117 times cut-4-before-0-0: a confirmed change is gone
       confirmed milk;           what was promised
       begun     milk;bread;     what was asked for, without an answer yet
       found     (nothing)       what the restart found
   ```

3. In `template/notes.blood`, put these two lines in place of the last four of `add`. The test passes.

   ```blood
       let all = "${read(path)?}$note;"
       std.sys.Fs.write_durable(path, std.bytes.of_str(all), .Stable)?
   ```

4. Now your own store. In `template/crash_tests.blood`, change two functions:
   - `work` is one life of your program. Before each change, call `Notes.begin(state)` with the whole state it leads to, in any words you like. Call `Notes.ack()` when your store has confirmed it.
   - `recover` opens the store as after a restart, and returns its state in the same words.

## What it checks

After every world, what the restart finds must be the last confirmed state, or one begun after it. So a confirmed change is there, a change nobody confirmed is there as a whole or not at all, and the store opens. Then the program goes on working and loses power again, because damage often shows only then.

| Option of `run` | Default | |
|---|---|---|
| `promise` | `.Confirmed` | `.InOrder` allows a power cut to take the newest changes, but only the newest |
| `weak_ordered_sync` | `false` | `SyncMode.Ordered` only orders writes, as on macOS |
| `seen_lasts` | `false` | What was seen after a kill survives a later power cut, although nobody confirmed it. SQLite does not promise this |
| `seeds` | 8 | Power cuts per place, each leaving other sectors and names behind |
| `cut_recovery`, `bad_disk` | `true` | Also cut the recovery. Also fail single writes and syncs, and fill the disk |
| `half_sectors` | `false` | A 512-byte sector may be half written |
| `shard`, `shards` | 0, 1 | `test "..." (seed: u64)` with `shard: seed, shards: 8` splits a long run |

- `report.assert_only(["the store does not open: ..."])` lets a failure pass that you know about, and nothing else.
- `crashcheck.replay("cut-36-after-1-0", options)` runs one world again.
- `Process.exit` ends the simulated process, also in the middle of a write.

## What it does not do

- It runs one thread of your program. Two writers at once are not tried.
- It only sees what `work` does. Write long and varied histories: a store that never compacts in `work` has not been checked for that. The time grows with the square of their length.
- The simulated disk is harsher than most file systems in one way: any sector can be lost while a later one lands. ext4 and xfs hide that at the end of a file. It is kinder in another: a new directory never gets lost.
- A dependency that calls C does not compile into this world. That is on purpose.
