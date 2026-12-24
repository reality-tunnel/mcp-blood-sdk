# Testing the journal across crashes

Run `blood test crash --engine native` in this workspace. The eight shards in
[the test](../conformance/crash/crash_tests.blood) exercise recovery of tasks,
the event log and pending webhooks. The simulated machine can interrupt
writes, syncs, renames and recovery itself. A known exception is `CannotOpen`
after a power cut leaves a hole in an unconfirmed record. This test does
not establish that every damaged journal can reopen.

The [checkpoint test](../conformance/crash/checkpoint_tests.blood) compares the
saved version with the number and order of its events after each restart.
It first requires that killing a writer between two separate commits can
leave version 1 with zero events. It then exercises the atomic operation,
allowing `CannotOpen` only for a simulated power cut.

To see what a client sees after rolling back a cursor, run
`blood build crash.main -o build/crash` and `build/crash cursors`.
This simulates 64 power cuts on storage where syncing orders writes but
can lose the newest changes. A client must receive the next event or a gap.

The [subject](../conformance/crash/server.blood) defines two operations.
`work` runs one life of the server. It calls `Notes.begin(state)` with the
expected state before each change and `Notes.ack()` on confirmation.
`recover` reopens the store and describes its state in the same terms.
Both use actual event cursors returned by the server.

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
