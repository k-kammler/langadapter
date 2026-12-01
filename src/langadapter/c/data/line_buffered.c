/* The line buffering of a utest.h test program's stdout on macOS, in place of
   coreutils' stdbuf, which there also flattens the program's symbol namespace.
   The adapter links this object first into each test program it links on
   macOS. Its constructor reads _STDBUF_O as coreutils' libstdbuf does, and
   with L makes stdout line-buffered, so the lines before a crash or a
   timeout reach the output. A suite run sets the variable, and a measurement
   does not, so its program's stdout stays fully buffered, as on Linux. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void __attribute__((constructor)) langadapter_c_line_buffered(void) {
  const char *mode = getenv("_STDBUF_O");
  if (mode != NULL && 0 == strcmp(mode, "L")) {
    setvbuf(stdout, NULL, _IOLBF, 0);
  }
}
