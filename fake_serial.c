/* PRoot extension: serial control lines for the bridge's virtual port.
 * GPL-2.0-or-later, like PRoot. */
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <talloc.h>
#include <unistd.h>

#include "extension/extension.h"
#include "syscall/sysnum.h"
#include "tracee/mem.h"
#include "tracee/reg.h"
#include "tracee/tracee.h"

/* One adapter, so one line state for all traced processes */
static int lines = TIOCM_DTR | TIOCM_RTS;

static bool is_fake(const Tracee *tracee, int fd)
{
	const char *port = getenv("FAKE_TTY");
	char link[64];
	struct stat a, b;

	snprintf(link, sizeof link, "/proc/%d/fd/%d", tracee->pid, fd);
	return port && !stat(link, &a) && !stat(port, &b)
		&& S_ISCHR(a.st_mode) && a.st_rdev == b.st_rdev;
}

static void notify(void)
{
	struct sockaddr_in sa;
	struct timeval wait = { 2, 0 };
	char msg[8], ack;
	int n, s;

	memset(&sa, 0, sizeof sa);
	sa.sin_family = AF_INET;
	sa.sin_port = htons(2218);
	sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
	n = snprintf(msg, sizeof msg, "%d %d\n",
		     !!(lines & TIOCM_DTR), !!(lines & TIOCM_RTS));

	s = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (s >= 0)
		setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &wait, sizeof wait);
	if (s < 0 || connect(s, (struct sockaddr *)&sa, sizeof sa)
	    || send(s, msg, n, MSG_NOSIGNAL) != n
	    || recv(s, &ack, 1, 0) != 1)
		fprintf(stderr, "fake_serial: bridge not responding\n");
	if (s >= 0)
		close(s);
}

/* Returns 1 if handled, 0 if not ours, -errno on error */
static int emulate(Tracee *tracee)
{
	Sysnum num = get_sysnum(tracee, ORIGINAL);
	unsigned int request;
	word_t addr;
	int value, status;

	if (num != PR_ioctl && num != PR_flock)
		return 0;
	if (!is_fake(tracee, (int) peek_reg(tracee, CURRENT, SYSARG_1)))
		return 0;
	if (num == PR_flock)
		return 1;

	request = (unsigned int) peek_reg(tracee, CURRENT, SYSARG_2);
	addr = peek_reg(tracee, CURRENT, SYSARG_3);

	if (request == TIOCMGET) {
		status = write_data(tracee, addr, &lines, sizeof lines);
		return status < 0 ? status : 1;
	}
	if (request != TIOCMBIS && request != TIOCMBIC && request != TIOCMSET)
		return 0;

	status = read_data(tracee, &value, addr, sizeof value);
	if (status < 0)
		return status;
	if (request == TIOCMBIS)
		lines |= value;
	else if (request == TIOCMBIC)
		lines &= ~value;
	else
		lines = value;
	notify();
	return 1;
}

int fake_serial_callback(Extension *extension, ExtensionEvent event,
			 intptr_t data1, intptr_t data2)
{
	static FilteredSysnum filtered[] = {
		{ PR_ioctl, FILTER_SYSEXIT },
		{ PR_flock, FILTER_SYSEXIT },
		FILTERED_SYSNUM_END,
	};
	Tracee *tracee;
	bool *voided;
	int status;

	(void) data2;

	switch (event) {
	case INITIALIZATION:
		extension->filtered_sysnums = filtered;
		return 0;
	case INHERIT_PARENT:
		return 1;	/* children get their own flag */
	case SYSCALL_ENTER_END:
	case SYSCALL_EXIT_END:
		break;
	default:
		return 0;
	}

	tracee = TRACEE(extension);
	if (!extension->config)
		extension->config = talloc_zero(extension, bool);
	voided = (bool *) extension->config;
	if (!voided)
		return -ENOMEM;

	if (event == SYSCALL_ENTER_END) {
		*voided = false;
		if ((int) data1 < 0)
			return 0;
		status = emulate(tracee);
		if (status <= 0)
			return status;
		set_sysnum(tracee, PR_void);
		*voided = true;
	}
	else if (*voided) {
		poke_reg(tracee, SYSARG_RESULT, 0);
		*voided = false;
	}
	return 0;
}
