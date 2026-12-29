/*
 *  Copyright (C) 2025  @stsp
 *
 *  This program is free software: you can redistribute it and/or modify
 *  it under the terms of the GNU General Public License as published by
 *  the Free Software Foundation, either version 2 of the License, or
 *  (at your option) any later version.
 *
 *  This program is distributed in the hope that it will be useful,
 *  but WITHOUT ANY WARRANTY; without even the implied warranty of
 *  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 *  GNU General Public License for more details.
 *
 *  You should have received a copy of the GNU General Public License
 *  along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */
#include <stdio.h>
#include <errno.h>
#include <sys/socket.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#ifdef __sun__
#include <sys/filio.h>
#endif
#include "cpu.h"
#include "int.h"
#include "dosemu_debug.h"
#include "utilities.h"
#include "emudpmi.h"
#include "msdoshlp.h"
#include "emu.h"
#include "vxd.h"

enum { SOCK_VER, SOCK_OPEN, SOCK_CLOSE, SOCK_BIND, SOCK_SENDTO,
       SOCK_RECVFROM, SOCK_SELECT, SOCK_CONNECT, SOCK_SEND, SOCK_RECV,
       SOCK_LISTEN, SOCK_ACONNECT, SOCK_ACCEPT, SOCK_GETSOCKNAME,
       SOCK_GETPEERNAME, SOCK_NBM, SOCK_GETFDS, SOCK_FIONREAD,
       SOCK_GETSOERR, SOCK_SOLINGER, SOCK_SOBCAST, SOCK_TCPNODELAY,
       SOCK_SENDMSG, SOCK_RECVMSG };

struct sock_s {
    int fd;
    unsigned int used:1;
    unsigned int nb:1;
};
#define SOCK_MAX 32
static struct sock_s socks[SOCK_MAX];
static int num_socks;

static struct dos_helper_s sock_hlp;

static struct sock_s *sock_alloc(void)
{
    struct sock_s *ret;
    int i;

    for (i = 0; i < num_socks; i++) {
        if (!socks[i].used)
            break;
    }
    if (i == num_socks) {
        if (num_socks >= SOCK_MAX) {
            error("socket table overflow\n");
            return NULL;
        }
        num_socks++;
    }
    ret = &socks[i];
    ret->used = 1;
    ret->nb = 0;
    return ret;
}

static void sock_free(struct sock_s *sock)
{
    sock->used = 0;
    while (num_socks && !socks[num_socks - 1].used)
        num_socks--;
}

struct sel_arg {
    fd_set rfds;
    fd_set wfds;
    fd_set efds;
};

static enum CbkRet select_cb(int arg0, void *arg, int nfds, int *r_err)
{
    struct sel_arg *sel = arg;
    /* select() clears the sets it gets, so every poll needs a fresh copy */
    struct sel_arg res = *sel;
    struct timeval to = {};
    int rc = RPT_SYSCALL(select(nfds, &res.rfds, &res.wfds, &res.efds, &to));
    *r_err = rc;
    if (rc == -1 && errno != EAGAIN) {
        error("select(): %s\n", strerror(errno));
        return CBK_ERR;
    }
    if (rc > 0) {
        *sel = res;
        return CBK_DONE;
    }
    return CBK_CONT;
}

#define SOCK_IDX(s) (s - socks)

#define CSOCK_ERR_INVALID_PARAM       0x00000100
#define CSOCK_ERR_NO_MEMORY           0x00000200
#define CSOCK_ERR_INVALID_SOCKET      0x00000300
#define CSOCK_ERR_ALREADY_BOUND       0x00000400
#define CSOCK_ERR_NOT_BOUND           0x00000500
#define CSOCK_ERR_ACCESS              0x00000600
#define CSOCK_ERR_INTERNAL            0x00000700
#define CSOCK_ERR_FD_INUSE            0x00000800
#define CSOCK_ERR_INFINITE_WAIT       0x00000900
#define CSOCK_ERR_NOT_CONNECTED       0x00000a00
#define CSOCK_ERR_WOULD_BLOCK         0x00000b00
#define CSOCK_ERR_NOT_LISTENING       0x00000c00

/* SOCK_SENDMSG and SOCK_RECVMSG take at most this many segments, the
 * least IOV_MAX that POSIX guarantees. Each is { uint32_t base;
 * uint32_t len; }, base translated like any buffer: 16:16 for real mode
 * and 16-bit clients, an offset from DS for 32-bit ones. */
#define CSOCK_IOV_MAX                 16

/* SOCK_RECVMSG flags */
#define CSOCK_MSG_PEEK                0x02

static int sockopt_err(const char *op)
{
    switch (errno) {
    case ENOPROTOOPT:   /* e.g. TCP_NODELAY on a UDP socket */
    case EOPNOTSUPP:
        return CSOCK_ERR_INVALID_PARAM;
    }
    error("%s: %s\n", op, strerror(errno));
    return CSOCK_ERR_INTERNAL;
}

/* SOCK_SOBCAST and SOCK_TCPNODELAY, like SOCK_NBM: ECX = 0 returns the
 * option in EDX (0 or 1), any other ECX sets it from EDX. */
static void bool_opt(cpuctx_t *scp, int fd, int level, int opt)
{
    int val = !!_edx, rc;
    socklen_t len = sizeof(val);

    if (_ecx)
        rc = setsockopt(fd, level, opt, &val, sizeof(val));
    else
        rc = getsockopt(fd, level, opt, &val, &len);
    if (rc) {
        _eax = sockopt_err(_ecx ? "setsockopt" : "getsockopt");
        _eflags |= CF;
        return;
    }
    if (!_ecx)
        _edx = !!val;
    _eax = 0;
}

/* Translates @cnt segments at @v into @iov. Returns -1 for a count out of
 * range or a segment that doesn't translate. */
static int iov_map(struct iovec *iov, const unsigned char *v, uint32_t cnt,
        void *(sel_adr)(unsigned short sel, unsigned int reg),
        unsigned short ds)
{
    uint32_t i;

    if (!v || cnt < 1 || cnt > CSOCK_IOV_MAX)
        return -1;
    for (i = 0; i < cnt; i++) {
        uint32_t base, len;

        memcpy(&base, v + i * 8, 4);
        memcpy(&len, v + i * 8 + 4, 4);
        iov[i].iov_base = len ? sel_adr(ds, base) : NULL;
        iov[i].iov_len = len;
        if (len && !iov[i].iov_base)
            return -1;
    }
    return 0;
}

/* SOCK_RECVMSG on a blocking socket, polled by handle_timeout() */
static enum CbkRet recvmsg_cb(int fd, void *arg, int flags, int *r_err)
{
    int rc = recvmsg(fd, arg, flags);
    *r_err = rc;
    if (rc == -1 && errno != EAGAIN) {
        error("recvmsg(): %s\n", strerror(errno));
        return CBK_ERR;
    }
    if (rc >= 0)
        return CBK_DONE;
    return CBK_CONT;
}

static void sock_handler(cpuctx_t *scp,
        void *(SEL_ADR)(unsigned short sel, unsigned int reg))
{
    struct sock_s *sock;
    int rc;

    _eflags &= ~CF;
    switch(_eax) {
        case SOCK_VER:
            L_printf("Starting ver()\n"); \
            if (_edi && _edi != 0xffff) {
                rc = tcp_get_driver_info(SEL_ADR(_ds, _esi), _edi);
                if (rc) {
                    _eax = CSOCK_ERR_INTERNAL;
                    _eflags |= CF;
                    break;
                }
            }
            _eax = 2;
            break;

        case SOCK_OPEN:
            L_printf("Starting open()\n"); \
            sock = sock_alloc();
            if (!sock) {
                _eax = CSOCK_ERR_FD_INUSE;
                _eflags |= CF;
                break;
            }
            if (_ebx == IPPROTO_TCP)
                sock->fd = socket(AF_INET, SOCK_STREAM, 0);
            else
                sock->fd = socket(AF_INET, SOCK_DGRAM, 0);
            if (sock->fd == -1) {
                perror("socket()");
                sock_free(sock);
                _eax = CSOCK_ERR_INTERNAL;
                _eflags |= CF;
                break;
            }
            fcntl(sock->fd, F_SETFL, O_NONBLOCK);
            _edi = SOCK_IDX(sock);
            _eax = 0;
            break;

#define TCP_PROLOG0 \
            if (_edi >= num_socks || !socks[_edi].used) { \
                error("socket %i not allocated\n", _edi); \
                _eax = CSOCK_ERR_INVALID_SOCKET; \
                _eflags |= CF; \
                break; \
            } \
            sock = &socks[_edi]

        case SOCK_CLOSE:
            TCP_PROLOG0;
            L_printf("Starting close()\n"); \
            close(sock->fd);
            sock_free(sock);
            _eax = 0;
            break;

#define TCP_PROLOG \
            struct sockaddr_in sa; \
            TCP_PROLOG0; \
            sa.sin_addr.s_addr = _ebx; \
            sa.sin_port = _edx; \
            sa.sin_family = AF_INET

#define TCP_IO(n, op, c) do { \
            __label__ _ok; \
            L_printf("Starting " n "\n"); \
            rc = op; \
            switch (rc) { \
            case 0: \
                /* EOF on a stream, an empty datagram on UDP */ \
                L_printf(n": EOF\n"); \
                _eax = 0; \
                _ecx = 0; \
                c \
                break; \
            case -1: \
                switch (errno) { \
                case EAGAIN: \
                case EALREADY: \
                case EINPROGRESS: \
                    _eax = CSOCK_ERR_WOULD_BLOCK; \
                    break; \
                case ENOTCONN: \
                case ECONNREFUSED: \
                case ETIMEDOUT: \
                case ENETUNREACH: \
                    _eax = CSOCK_ERR_NOT_CONNECTED; \
                    break; \
                case EISCONN: \
                    goto _ok; \
                default: \
                    error(n": %s\n", strerror(errno)); \
                    _eax = CSOCK_ERR_INTERNAL; \
                    break; \
                } \
                _eflags |= CF; \
                break; \
            default: \
_ok: \
                _eax = 0; \
                _ecx = rc; \
                c \
                break; \
            } \
            L_printf("Ending " n "\n"); \
} while (0)

#define TCP_IO_B(cbk, arg, arg2, arg3, c) do { \
    switch (handle_timeout(0xffff, cbk, arg, arg2, arg3, &rc)) { \
        case -1: \
            switch (errno) { \
            case ENOTCONN: \
            case ECONNREFUSED: \
            case ETIMEDOUT: \
            case ENETUNREACH: \
                _eax = CSOCK_ERR_NOT_CONNECTED; \
                break; \
            default: \
                error("TCP: %s\n", strerror(errno)); \
                _eax = CSOCK_ERR_INTERNAL; \
                break; \
            } \
            _eflags |= CF; \
            break; \
        case 0: /* EISCONN also comes here */ \
            _eax = 0; \
            _ecx = rc; \
            c \
            break; \
        case 1: \
            dosemu_error("inf timeout elapsed?\n"); \
            _eax = CSOCK_ERR_WOULD_BLOCK; \
            _eflags |= CF; \
            break; \
    } \
} while (0)

#define TCP_IO_B5(cbk, arg, arg2, arg3, arg4, arg5, c) do { \
    switch (handle_blk(cbk, arg, arg2, arg3, arg4, arg5, &rc)) { \
        case -1: \
            switch (errno) { \
            case EAGAIN: \
                dosemu_error("blocking mode doesn't work?\n"); \
                _eax = CSOCK_ERR_WOULD_BLOCK; \
                break; \
            case ENOTCONN: \
            case ECONNREFUSED: \
                _eax = CSOCK_ERR_NOT_CONNECTED; \
                break; \
            default: \
                error("TCP: %s\n", strerror(errno)); \
                _eax = CSOCK_ERR_INTERNAL; \
                break; \
            } \
            _eflags |= CF; \
            break; \
        case 0: \
            _eax = 0; \
            _ecx = rc; \
            c \
            break; \
    } \
} while (0)

        case SOCK_BIND: {
            TCP_PROLOG;

            L_printf("Starting bind()\n"); \
            rc = bind(sock->fd, (struct sockaddr *)&sa, sizeof(sa));
            if (rc) {
                error("TCP bind to port %i: %s\n", _edx, strerror(errno));
                _eax = CSOCK_ERR_ALREADY_BOUND;
                _eflags |= CF;
                break;
            }
            _eax = 0;
            break;
        }

        case SOCK_SENDTO: {
            TCP_PROLOG;
            TCP_IO("UDP sendto", sendto(sock->fd, SEL_ADR(_ds, _esi), _ecx, 0,
                    (struct sockaddr *)&sa, sizeof(sa)),);
            break;
        }

        case SOCK_RECVFROM: {
            struct sockaddr_in sa = {};
            socklen_t len = sizeof(sa);
            TCP_PROLOG0;
            if (sock->nb)
                TCP_IO("UDP recvfrom", recvfrom(sock->fd, SEL_ADR(_ds, _esi), _ecx, 0,
                    (struct sockaddr *)&sa, &len),
                    _ebx = sa.sin_addr.s_addr;
                    _edx = sa.sin_port;
                );
            else
                TCP_IO_B5(recvfrom_cb, sock->fd, SEL_ADR(_ds, _esi), _ecx,
                    (struct sockaddr *)&sa, &len,
                    _ebx = sa.sin_addr.s_addr;
                    _edx = sa.sin_port;
                );
            break;
        }

        case SOCK_SELECT: {
            struct sel_arg sel = {};
            int i, err = 0, nfds = -1;

            L_printf("Starting select()\n"); \
            for (i = 0; i < num_socks; i++) {
                sock = &socks[i];
                int used = 0;
                if (!sock->used)
                    continue;
                if ((1 << i) & _ebx) {
                    FD_SET(sock->fd, &sel.rfds);
                    used++;
                }
                if ((1 << i) & _ecx) {
                    FD_SET(sock->fd, &sel.wfds);
                    used++;
                }
                if ((1 << i) & _edx) {
                    FD_SET(sock->fd, &sel.efds);
                    used++;
                }
                if (used && nfds < sock->fd)
                    nfds = sock->fd;
            }
            nfds++;
            switch (handle_timeout_us(_edi, select_cb,
                    -1, &sel, nfds, &err)) {
                case 0:
                    _ebx = _ecx = _edx = 0;
                    _eax = err;
                    for (i = 0; i < num_socks; i++) {
                        sock = &socks[i];
                        /* a free slot keeps its stale fd */
                        if (!sock->used)
                            continue;
                        if (FD_ISSET(sock->fd, &sel.rfds))
                            _ebx |= 1 << i;
                        if (FD_ISSET(sock->fd, &sel.wfds))
                            _ecx |= 1 << i;
                        if (FD_ISSET(sock->fd, &sel.efds))
                            _edx |= 1 << i;
                    }
                    break;
                case -1:
                    _eax = CSOCK_ERR_INTERNAL;
                    _eflags |= CF;
                    break;
                case 1:
                    /* timeout */
                    _ebx = _ecx = _edx = 0;
                    _eax = 0;
                    break;
            }
            break;
        }

        case SOCK_CONNECT: {
            TCP_PROLOG;

            if (sock->nb)
                TCP_IO("TCP connect", connect(sock->fd,
                        (struct sockaddr *)&sa, sizeof(sa)),);
            else
                TCP_IO_B(conn_cb, sock->fd,
                        (struct sockaddr *)&sa, sizeof(sa),);
            break;
        }

        case SOCK_SEND:
            TCP_PROLOG0;
            TCP_IO("TCP send", send(sock->fd, SEL_ADR(_ds, _esi), _ecx, 0),);
            break;

        case SOCK_RECV:
            TCP_PROLOG0;
            if (sock->nb)
                TCP_IO("TCP recv", recv(sock->fd, SEL_ADR(_ds, _esi), _ecx, 0),);
            else
                TCP_IO_B(recv_cb, sock->fd, SEL_ADR(_ds, _esi), _ecx,);
            break;

        case SOCK_LISTEN:
            TCP_PROLOG0;

            L_printf("Starting listen()\n"); \
            rc = listen(sock->fd, _ecx);
            if (rc) {
                error("TCP listen: %s\n", strerror(errno));
                _eax = CSOCK_ERR_INTERNAL;
                _eflags |= CF;
                break;
            }
            _eax = 0;
            break;

        case SOCK_ACONNECT:
            // NIY
            break;

        case SOCK_ACCEPT: {
            TCP_PROLOG0;
            struct sock_s *s;
            struct sockaddr_in sa;
            socklen_t len = sizeof(sa);

#define ACOD \
            s = sock_alloc(); \
            if (!s) { \
                close(rc); \
                _eax = CSOCK_ERR_INTERNAL; \
                _eflags |= CF; \
                break; \
            } \
            s->fd = rc; \
            _edx = SOCK_IDX(s); \
            _eax = 0; \
            _ebx = sa.sin_port; \
            _ecx = sa.sin_addr.s_addr;

            L_printf("Starting accept()\n"); \
            if (sock->nb)
                TCP_IO("TCP accept",
                    accept(sock->fd, (struct sockaddr *)&sa, &len),
                    ACOD);
            else
                TCP_IO_B(accept_cb, sock->fd, (struct sockaddr *)&sa,
                    sizeof(sa), ACOD);
            break;
        }

        case SOCK_GETSOCKNAME: {
            TCP_PROLOG0;
            struct sockaddr_in sa;
            socklen_t len = sizeof(sa);

            L_printf("Starting getsockname()\n"); \
            rc = getsockname(sock->fd, (struct sockaddr *)&sa, &len);
            if (rc) {
                error("TCP getsockname: %s\n", strerror(errno));
                _eax = CSOCK_ERR_INTERNAL;
                _eflags |= CF;
                break;
            }
            _eax = 0;
            _ebx = sa.sin_port;
            _ecx = sa.sin_addr.s_addr;
            break;
        }

        case SOCK_GETPEERNAME: {
            TCP_PROLOG0;
            struct sockaddr_in sa;
            socklen_t len = sizeof(sa);

            L_printf("Starting getpeername()\n"); \
            rc = getpeername(sock->fd, (struct sockaddr *)&sa, &len);
            if (rc) {
                error("TCP getpeername: %s\n", strerror(errno));
                _eax = CSOCK_ERR_INTERNAL;
                _eflags |= CF;
                break;
            }
            _eax = 0;
            _ebx = sa.sin_port;
            _ecx = sa.sin_addr.s_addr;
            break;
        }

        case SOCK_NBM:
            TCP_PROLOG0;

            L_printf("Starting nonblock()\n"); \
            if (!_ecx)
                _edx = sock->nb;
            else
                sock->nb = !!_edx;
            _eax = 0;
            break;

        case SOCK_GETFDS: {
            int i;

            L_printf("Starting getfds()\n"); \
            _eax = 0;
            for (i = 0; i < num_socks; i++) {
                sock = &socks[i];
                if (!sock->used)
                    continue;
                _eax |= 1 << i;
            }
            break;
        }

        /* dosemu2-specific */
        case SOCK_FIONREAD:
            TCP_PROLOG0;

            L_printf("Starting fionread()\n"); \
            rc = ioctl(sock->fd, FIONREAD, &_ecx);
            if (rc) {
                _eax = CSOCK_ERR_INTERNAL;
                _eflags |= CF;
                break;
            }
            _eax = 0;
            break;

        case SOCK_GETSOERR: {
            TCP_PROLOG0;
            socklen_t len = 4;

            L_printf("Starting getsoerr()\n"); \
            rc = getsockopt(sock->fd, SOL_SOCKET, SO_ERROR, &_edx, &len);
            if (rc) {
                _eax = CSOCK_ERR_INTERNAL;
                _eflags |= CF;
                break;
            }
            _eax = 0;
            break;
        }

        case SOCK_SOLINGER: {
            TCP_PROLOG0;
            struct linger lin;

            L_printf("Starting solinger()\n"); \
            lin.l_onoff = _ecx;
            lin.l_linger = _edx;
            rc = setsockopt(sock->fd, SOL_SOCKET, SO_LINGER, &lin,
                    sizeof(lin));
            if (rc) {
                _eax = CSOCK_ERR_INTERNAL;
                _eflags |= CF;
                break;
            }
            _eax = 0;
            break;
        }

        case SOCK_SOBCAST:
            TCP_PROLOG0;
            L_printf("Starting sobcast()\n"); \
            bool_opt(scp, sock->fd, SOL_SOCKET, SO_BROADCAST);
            break;

        case SOCK_TCPNODELAY:
            TCP_PROLOG0;
            L_printf("Starting tcpnodelay()\n"); \
            bool_opt(scp, sock->fd, IPPROTO_TCP, TCP_NODELAY);
            break;

        case SOCK_SENDMSG: {
            TCP_PROLOG;
            struct iovec iov[CSOCK_IOV_MAX];
            struct msghdr msg = {};

            L_printf("Starting sendmsg()\n"); \
            if (iov_map(iov, SEL_ADR(_ds, _esi), _ecx, SEL_ADR, _ds)) {
                _eax = CSOCK_ERR_INVALID_PARAM;
                _eflags |= CF;
                break;
            }
            msg.msg_iov = iov;
            msg.msg_iovlen = _ecx;
            /* EBX = 0 sends to the connected peer. Only an unconnected
             * socket may name an address: the BSDs refuse one on a
             * connected socket with EISCONN, which TCP_IO would take for
             * a finished connect. */
            if (_ebx) {
                struct sockaddr_in peer;
                socklen_t len = sizeof(peer);

                if (getpeername(sock->fd, (struct sockaddr *)&peer, &len) == 0) {
                    _eax = CSOCK_ERR_INVALID_PARAM;
                    _eflags |= CF;
                    break;
                }
                msg.msg_name = &sa;
                msg.msg_namelen = sizeof(sa);
            }
            TCP_IO("sendmsg", sendmsg(sock->fd, &msg, 0),);
            break;
        }

        case SOCK_RECVMSG: {
            struct sockaddr_in sa = {};
            struct iovec iov[CSOCK_IOV_MAX];
            struct msghdr msg = {};
            int flags = 0;

            TCP_PROLOG0;
            L_printf("Starting recvmsg()\n"); \
            if (iov_map(iov, SEL_ADR(_ds, _esi), _ecx, SEL_ADR, _ds) ||
                    (_edx & ~CSOCK_MSG_PEEK)) {
                _eax = CSOCK_ERR_INVALID_PARAM;
                _eflags |= CF;
                break;
            }
            if (_edx & CSOCK_MSG_PEEK)
                flags |= MSG_PEEK;
            msg.msg_name = &sa;
            msg.msg_namelen = sizeof(sa);
            msg.msg_iov = iov;
            msg.msg_iovlen = _ecx;
            if (sock->nb)
                TCP_IO("recvmsg", recvmsg(sock->fd, &msg, flags),
                    _ebx = sa.sin_addr.s_addr;
                    _edx = sa.sin_port;
                );
            else
                TCP_IO_B(recvmsg_cb, sock->fd, &msg, flags,
                    _ebx = sa.sin_addr.s_addr;
                    _edx = sa.sin_port;
                );
            break;
        }
    }
}

static void pm_to_rm_regs(cpuctx_t *scp)
{
    REG(eflags) = _eflags;
    REG(eax) = _eax;
    REG(ebx) = _ebx;
    REG(ecx) = _ecx;
    REG(edx) = _edx;
    REG(esi) = _esi;
    REG(edi) = _edi;
    REG(ebp) = _ebp;
    SREG(ds) = _ds;
    SREG(es) = _es;
    SREG(fs) = _fs;
    SREG(gs) = _gs;
}

static void rm_to_pm_regs(cpuctx_t *scp)
{
#define CP_16_32(reg) do { \
    _##reg = REG(reg); \
} while(0)
    _eflags = REG(eflags);
    CP_16_32(eax);
    CP_16_32(ebx);
    CP_16_32(ecx);
    CP_16_32(edx);
    CP_16_32(esi);
    CP_16_32(edi);
    CP_16_32(ebp);
    _ds = SREG(ds);
    _es = SREG(es);
    _fs = SREG(fs);
    _gs = SREG(gs);
}

static void *_SEG_ADR(unsigned short seg, unsigned int off)
{
    unsigned short _seg = off >> 16;
    off &= 0xffff;
    dosaddr_t lin = SEGOFF2LINEAR(_seg, off);
    if (lin >= LOWMEM_SIZE + HMASIZE)
        return NULL;
    return LINEAR2UNIX(lin);
}

static void *SEL_ADR16(unsigned short sel, unsigned int off)
{
    return SEL_ADR(off >> 16, off & 0xffff);
}

void sock_rm_handler(void)
{
    cpuctx_t sc = {};
    rm_to_pm_regs(&sc);
    sock_handler(&sc, _SEG_ADR);
    pm_to_rm_regs(&sc);
}

static void sock_thr(void *arg)
{
    cpuctx_t *scp = arg;
    sock_handler(scp, dpmi_is_32() ? SEL_ADR : SEL_ADR16);
}

void VXD_Sock(cpuctx_t *scp)
{
    if (!sock_hlp.tid)
        doshlp_setup(&sock_hlp, "sock vxd", sock_thr, dpmi_retf);
    _eip = sock_hlp.entry;
}
