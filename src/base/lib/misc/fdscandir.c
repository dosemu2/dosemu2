/* ported from musl by @stsp, MIT license */
/* changes to the original code:
 * - use `fdopendir(dup(dfd))` instead of `opendir(dfd)`
 * - `if (cmp && cnt)` instead of the original `if (cmp)` (bugfix)
 */

#include <dirent.h>
#include <string.h>
#include <stdlib.h>
#include <stdint.h>
#include <errno.h>
#include <stddef.h>
#include <unistd.h>
#include "utilities.h"

int fdscandir(int dfd, struct dirent ***res,
	int (*sel)(const struct dirent *),
	int (*cmp)(const struct dirent **, const struct dirent **))
{
	/*
	 * FreeBSD's fdopendir() primes the directory stream by reading the
	 * first batch of entries with getdirentries(), which advances the
	 * file offset of the fd. dup() shares that offset, so when the same
	 * fd was already fdopendir()ed by the caller, the scan below would
	 * start from a stale position (or from the end). Rewind best-effort:
	 * on libc's that do not prime this is a harmless no-op.
	 */
	(void)lseek(dfd, 0, SEEK_SET);
	DIR *d = fdopendir(dup(dfd));
	struct dirent *de, **names=0, **tmp;
	size_t cnt=0, len=0;
	int old_errno = errno;

	if (!d) return -1;

	while ((de = readdir(d))) {
		if (sel && !sel(de)) continue;
		if (cnt >= len) {
			len = 2*len+1;
			if (len > SIZE_MAX/sizeof *names) break;
			tmp = realloc(names, len * sizeof *names);
			if (!tmp) break;
			names = tmp;
		}
		names[cnt] = malloc(de->d_reclen);
		if (!names[cnt]) break;
		memcpy(names[cnt++], de, de->d_reclen);
	}

	closedir(d);

	if (de) {
		if (names) while (cnt-->0) free(names[cnt]);
		free(names);
		return -1;
	}
	errno = old_errno;

	if (cmp && cnt)
		qsort(names, cnt, sizeof *names, (int (*)(const void *, const void *))cmp);
	*res = names;
	return cnt;
}
