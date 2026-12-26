# Changelog

## 0.1.0 (unreleased)

The first version, for version 0.1 of the protocol.

### Since it became public

- `async with session.search(params) as search:` stops the search however the block is left, and so
  does `with` in the blocking face.
- After the end of a session every call fails with its error, also one whose params do not fit.
- `set_options` refuses integers beyond 2^53 - 1. Fields that the program adds (`x-...`) are refused
  if other languages could not read them: more than 100 levels, or a number beyond a double.
- Half of a surrogate pair anywhere in a message ends the session, and so does a number beyond a
  double in a field that the protocol knows.
- `nan` is refused as a time limit. It could bring down the event loop.
- The progress that waits for the program is limited to 16 MiB too, and needs no more memory than
  that.
- After a time limit on the start, the blocking face leaves the engine two seconds to end by itself.
  The caller does not wait for that.
- The crash of an engine is seen after half a second instead of one, if a program that it has started
  still holds its pipes.
- On Windows batch files are refused under names such as `x.bat.` too.
