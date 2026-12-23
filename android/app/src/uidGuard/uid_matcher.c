// Android per-app VPN guard for kernels that expose xt_bpf instead of xt_owner.
// One equality test on the socket owner's UID. Never reads packet data, opens
// sockets, changes routing, loads external programs or accesses other BPF pins.
#include <stddef.h>
#include <linux/bpf.h>
#include <linux/magic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <unistd.h>

static int bpf(enum bpf_cmd op, union bpf_attr *args) {
    return (int)syscall(__NR_bpf, op, args, sizeof(*args));
}

static int match_uid(int uid) {
    const struct bpf_insn filter[] = {
        { .code=BPF_JMP|BPF_CALL, .imm=BPF_FUNC_get_socket_uid },
        { .code=BPF_JMP|BPF_JEQ|BPF_K, .dst_reg=BPF_REG_0, .off=2, .imm=uid },
        { .code=BPF_ALU64|BPF_MOV|BPF_K, .dst_reg=BPF_REG_0, .imm=0 },
        { .code=BPF_JMP|BPF_EXIT },
        { .code=BPF_ALU64|BPF_MOV|BPF_K, .dst_reg=BPF_REG_0, .imm=1 },
        { .code=BPF_JMP|BPF_EXIT },
    };
    union bpf_attr args = {0};
    args.prog_type=BPF_PROG_TYPE_SOCKET_FILTER;
    args.insn_cnt=sizeof(filter)/sizeof(filter[0]);
    args.insns=(uintptr_t)filter;
    args.license=(uintptr_t)"GPL";
    return bpf(BPF_PROG_LOAD, &args);
}

static int info(int fd, struct bpf_prog_info *out) {
    union bpf_attr attr = {0};
    attr.info.bpf_fd=fd;
    attr.info.info_len=sizeof(*out);
    attr.info.info=(uintptr_t)out;
    return bpf(BPF_OBJ_GET_INFO_BY_FD, &attr) == 0 &&
           attr.info.info_len >= offsetof(struct bpf_prog_info, tag) + BPF_TAG_SIZE &&
           out->type == BPF_PROG_TYPE_SOCKET_FILTER;
}

int main(int argc, char **argv) {
    if (argc != 4 || getuid() != 0 || geteuid() != 0) return 2;
    const char *action=argv[1], *scope=argv[2], *arg=argv[3];
    if (strcmp(action,"pin") && strcmp(action,"verify") && strcmp(action,"unpin")) return 2;
    if (strlen(scope)!=20 || strspn(scope,"0123456789abcdef")!=20 ||
        strlen(arg)!=5 || arg[0]!='1' || strspn(arg,"0123456789")!=5) return 2;
    int uid=0;
    for (int i=0;i<5;i++) uid=uid*10+arg[i]-'0';
    struct statfs fs;
    if (statfs("/sys/fs/bpf",&fs) || (uint32_t)fs.f_type != (uint32_t)BPF_FS_MAGIC) return 3;
    char path[96];
    int written=snprintf(path,sizeof(path),"/sys/fs/bpf/sphere_v6_%s_%s",scope,arg);
    if (written<0 || (size_t)written>=sizeof(path)) return 3;
    umask(0077);
    int known=match_uid(uid);
    if (known<0) return 4;
    union bpf_attr args = {0};
    args.pathname=(uintptr_t)path;
    if (!strcmp(action,"pin")) {
        args.bpf_fd=known;
        if (bpf(BPF_OBJ_PIN,&args)!=0) return 5;
    }
    args.bpf_fd=0;
    struct stat st;
    if (lstat(path,&st) || !S_ISREG(st.st_mode) || st.st_uid!=0 || (st.st_mode&0077)) return 6;
    int pinned=bpf(BPF_OBJ_GET,&args);
    struct bpf_prog_info desired={0}, actual={0};
    if (pinned<0 || !info(known,&desired) || !info(pinned,&actual) ||
        memcmp(desired.tag,actual.tag,BPF_TAG_SIZE)!=0) return 7;
    if (!strcmp(action,"unpin") && unlink(path)!=0) return 8;
    return 0;
}
