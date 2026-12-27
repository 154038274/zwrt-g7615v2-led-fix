#!/usr/bin/env python3
"""
Plan B: extend the native zte-pond daemon so the net (broadband) LED follows
the WAN uplink, event-driven via netifd ubus, with an automatic bridge/
transparent fallback to the PON registration state.

Mode (net LED, role `net`):
  2 = solid : wan / wan_6 online (up, has address)
  1 = blink : pending (dialing) or up without an address yet
  0 = off   : routed uplink down
  -2 bridge/transparent (proto "none", or no wan object) : hand back to PON

The daemon keeps one persistent ubus context, subscribes to the
`network.interface.wan` and `network.interface.wan_6` objects, and refreshes
the cached state only when an event dirties it. There is no shell polling
loop, no second daemon, and no UCI switch: routed uplink follows WAN, bridged
uplink follows PON automatically, with no model-specific check.

The script is idempotent and aborts loudly if the upstream source no longer
matches.

Usage:
    python3 patch_pon_wan_net_led.py <zwrt_dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

PKG_REL = "package/zte/zte-pon-tools"


def replace1(text: str, old: str, new: str, label: str) -> str:
    """Replace one exact occurrence; idempotent if `new` already present."""
    if new in text:
        return text
    if old not in text:
        sys.exit(f"[pon-wan-led] anchor not found: {label}")
    return text.replace(old, new, 1)


# ---------------------------------------------------------------------------
# zte_pond.h
# ---------------------------------------------------------------------------

H_FWD_ANCHOR = '#include "fttr_event.h"\n'
H_FWD_ADD = H_FWD_ANCHOR + (
    "\nstruct ubus_context;\n"
    "struct ubus_subscriber;\n"
)

H_CTX_ANCHOR = "\tbool led_net_uci_owned;\n"
H_CTX_ADD = H_CTX_ANCHOR + (
    "\tint8_t led_net_wan_mode;    /* -1 unknown/bridge, 0 off, 1 dialing, 2 online */\n"
    "\tbool led_net_wan_dirty;     /* netifd event arrived: refresh WAN state once */\n"
    "\tstruct ubus_context *led_net_ubus;\n"
    "\tstruct ubus_subscriber *led_net_sub_wan;\n"
    "\tstruct ubus_subscriber *led_net_sub_wan6;\n"
    "\tuint64_t next_net_resub_ms;\n"
)


def patch_header(text: str) -> str:
    text = replace1(text, H_FWD_ANCHOR, H_FWD_ADD, "ubus forward declarations")
    text = replace1(text, H_CTX_ANCHOR, H_CTX_ADD, "ctx net ubus fields")
    return text


# ---------------------------------------------------------------------------
# main.c
# ---------------------------------------------------------------------------

MAIN_INCLUDE_ANCHOR = "#include <dirent.h>\n"
MAIN_INCLUDE_ADD = (
    "#include <libubus.h>\n"
    "#include <libubox/blobmsg.h>\n"
) + MAIN_INCLUDE_ANCHOR

MAIN_INIT_ANCHOR = "\tctx->led_net_mode = -1;\n"
MAIN_INIT_ADD = MAIN_INIT_ANCHOR + (
    "\tctx->led_net_wan_mode = -1;\n"
    "\tctx->led_net_wan_dirty = false;\n"
    "\tctx->led_net_ubus = NULL;\n"
    "\tctx->led_net_sub_wan = NULL;\n"
    "\tctx->led_net_sub_wan6 = NULL;\n"
    "\tctx->next_net_resub_ms = 0;\n"
)

HELPER_ANCHOR = "static void pon_leds_update_net(struct zte_pond_ctx *ctx)\n"

HELPER_BLOCK = """\
/*
 * WAN uplink state for the net (broadband) LED. The daemon subscribes to the
 * netifd interface objects and refreshes on their up/down/address events instead
 * of polling on a timer. The IPv4 (`wan`) and IPv6 (`wan_6`) objects are both
 * considered. A bridged/transparent uplink (proto "none", or no wan object)
 * hands the lamp back to the PON registration state.
 */
enum { WAN_IF_UP, WAN_IF_PENDING, WAN_IF_V4, WAN_IF_V6, WAN_IF_PROTO, __WAN_IF_MAX };
static const struct blobmsg_policy wan_if_policy[] = {
\t[WAN_IF_UP]      = { .name = "up",       .type = BLOBMSG_TYPE_BOOL },
\t[WAN_IF_PENDING] = { .name = "pending",  .type = BLOBMSG_TYPE_BOOL },
\t[WAN_IF_V4]      = { .name = "ipv4-address", .type = BLOBMSG_TYPE_ARRAY },
\t[WAN_IF_V6]      = { .name = "ipv6-address", .type = BLOBMSG_TYPE_ARRAY },
\t[WAN_IF_PROTO]   = { .name = "proto",    .type = BLOBMSG_TYPE_STRING },
};

struct wan_if_cb_data {
\tbool up;
\tbool pending;
\tbool v4;
\tbool v6;
\tchar proto[16];
};

static struct zte_pond_ctx *g_led_net_ctx;

static void wan_if_cb(struct ubus_request *req, int type,
\t\t      struct blob_attr *msg)
{
\tstruct wan_if_cb_data *d = req->priv;
\tstruct blob_attr *tb[__WAN_IF_MAX];

\t(void)type;
\tif (!msg || !d)
\t\treturn;
\tmemset(tb, 0, sizeof(tb));
\tif (blobmsg_parse(wan_if_policy, __WAN_IF_MAX, tb,
\t\t\t  blob_data(msg), blob_len(msg)) != 0)
\t\treturn;
\tif (tb[WAN_IF_UP])
\t\td->up = blobmsg_get_bool(tb[WAN_IF_UP]);
\tif (tb[WAN_IF_PENDING])
\t\td->pending = blobmsg_get_bool(tb[WAN_IF_PENDING]);
\tif (tb[WAN_IF_V4])
\t\td->v4 = blobmsg_data_len(tb[WAN_IF_V4]) > 0;
\tif (tb[WAN_IF_V6])
\t\td->v6 = blobmsg_data_len(tb[WAN_IF_V6]) > 0;
\tif (tb[WAN_IF_PROTO]) {
\t\tconst char *p = blobmsg_get_string(tb[WAN_IF_PROTO]);

\t\tstrncpy(d->proto, p ? p : "", sizeof(d->proto) - 1);
\t\td->proto[sizeof(d->proto) - 1] = '\\0';
\t}
}

static int wan_if_query(struct ubus_context *ub, const char *obj,
\t\t\tstruct wan_if_cb_data *d)
{
\tstruct blob_buf b = { 0 };
\tuint32_t id = 0;

\tmemset(d, 0, sizeof(*d));
\tblob_buf_init(&b, 0);
\tif (ubus_lookup_id(ub, obj, &id) != UBUS_STATUS_OK)
\t\tgoto out;
\tif (ubus_invoke(ub, id, "status", b.head, wan_if_cb, d, 200) !=
\t    UBUS_STATUS_OK)
\t\tgoto out;
\tblob_buf_free(&b);
\treturn 0;
out:
\tblob_buf_free(&b);
\treturn -1;
}

/* 2 online, 1 dialing, 0 off, -2 bridged/transparent, -1 query error */
static int wan_if_link_mode(struct zte_pond_ctx *ctx)
{
\tstruct ubus_context *ub = ctx->led_net_ubus;
\tstruct wan_if_cb_data wan, wan6;
\tbool online = false, dialing = false, have_any = false, routed = false;

\tif (!ub)
\t\treturn -1;

\tif (wan_if_query(ub, "network.interface.wan", &wan) == 0) {
\t\thave_any = true;
\t\tif (wan.proto[0] && strcmp(wan.proto, "none") != 0)
\t\t\trouted = true;
\t\tif (wan.up && wan.v4)
\t\t\tonline = true;
\t\tif (wan.pending)
\t\t\tdialing = true;
\t}
\tif (wan_if_query(ub, "network.interface.wan_6", &wan6) == 0) {
\t\thave_any = true;
\t\tif (wan6.up && wan6.v6)
\t\t\tonline = true;
\t\tif (wan6.pending)
\t\t\tdialing = true;
\t}
\tif (!have_any || !routed)
\t\treturn -2;
\treturn online ? 2 : dialing ? 1 : 0;
}

static int led_net_wan_cb(struct ubus_context *ub, struct ubus_object *obj,
\t\t\t  struct ubus_request_data *req, const char *type,
\t\t\t  struct blob_attr *msg)
{
\t(void)ub; (void)obj; (void)req; (void)type; (void)msg;
\tif (g_led_net_ctx)
\t\tg_led_net_ctx->led_net_wan_dirty = true;
\treturn 0;
}

static void led_net_wan_remove_cb(struct ubus_context *ub,
\t\t\t\t  struct ubus_subscriber *sub, uint32_t id)
{
\t(void)ub; (void)sub; (void)id;
}

static void led_net_sub_setup_one(struct ubus_context *ub,
\t\t\t\t  struct ubus_subscriber *sub, const char *obj)
{
\tuint32_t id;

\tmemset(sub, 0, sizeof(*sub));
\tsub->cb = led_net_wan_cb;
\tsub->remove_cb = led_net_wan_remove_cb;
\tif (ubus_lookup_id(ub, obj, &id) != UBUS_STATUS_OK)
\t\treturn;
\tif (ubus_register_subscriber(ub, sub) != UBUS_STATUS_OK)
\t\treturn;
\tubus_subscribe(ub, sub, id);
}

static void led_net_ubus_setup(struct zte_pond_ctx *ctx)
{
\tstruct ubus_context *ub;

\tif (ctx->led_net_ubus)
\t\treturn;
\tub = ubus_connect(NULL);
\tif (!ub)
\t\treturn;
\tctx->led_net_ubus = ub;
\tg_led_net_ctx = ctx;
\tctx->led_net_sub_wan = calloc(1, sizeof(*ctx->led_net_sub_wan));
\tctx->led_net_sub_wan6 = calloc(1, sizeof(*ctx->led_net_sub_wan6));
\tif (ctx->led_net_sub_wan)
\t\tled_net_sub_setup_one(ub, ctx->led_net_sub_wan,
\t\t\t\t      "network.interface.wan");
\tif (ctx->led_net_sub_wan6)
\t\tled_net_sub_setup_one(ub, ctx->led_net_sub_wan6,
\t\t\t\t      "network.interface.wan_6");
\tctx->led_net_wan_dirty = true;
}

static int net_mode_wan_or_pon(struct zte_pond_ctx *ctx, int8_t pon_net_mode)
{
\tint w;
\tuint64_t now;

\tnow = zte_mono_ms();
\tif (!ctx->led_net_ubus && now >= ctx->next_net_resub_ms) {
\t\tctx->next_net_resub_ms = now + 10000ULL;
\t\tled_net_ubus_setup(ctx);
\t}
\tif (!ctx->led_net_ubus)
\t\treturn pon_net_mode;

\t/* Connected but no interface object bound yet (netifd not up): retry the
\t * subscription on the same slow timer instead of reconnecting each pass. */
\tif (!ctx->led_net_sub_wan && !ctx->led_net_sub_wan6) {
\t\tif (now >= ctx->next_net_resub_ms) {
\t\t\tctx->next_net_resub_ms = now + 10000ULL;
\t\t\tubus_free(ctx->led_net_ubus);
\t\t\tfree(ctx->led_net_sub_wan);
\t\t\tfree(ctx->led_net_sub_wan6);
\t\t\tctx->led_net_ubus = NULL;
\t\t\tctx->led_net_sub_wan = NULL;
\t\t\tctx->led_net_sub_wan6 = NULL;
\t\t\tled_net_ubus_setup(ctx);
\t\t}
\t\tif (!ctx->led_net_ubus)
\t\t\treturn pon_net_mode;
\t}

\tif (ctx->led_net_wan_dirty) {
\t\tctx->led_net_wan_dirty = false;
\t\tw = wan_if_link_mode(ctx);
\t\tif (w == -2) {          /* bridged/transparent: keep the PON state */
\t\t\tctx->led_net_wan_mode = -1;
\t\t\treturn pon_net_mode;
\t\t}
\t\tif (w >= 0)
\t\t\tctx->led_net_wan_mode = w;
\t}
\treturn ctx->led_net_wan_mode >= 0 ? ctx->led_net_wan_mode : 0;
}

"""

# Three upstream net_mode computations to reroute through net_mode_wan_or_pon.
MAIN_NET_UPDATE = (
    "\tnet_mode = (ctx->channel_available && ctx->service_ready) ? 2 : 0;\n"
)
MAIN_NET_UPDATE_NEW = (
    "\tnet_mode = net_mode_wan_or_pon(ctx,\n"
    "\t\t(ctx->channel_available && ctx->service_ready) ? 2 : 0);\n"
)

MAIN_NET_EPON = (
    "\t\tnet_mode = (mpcp_up &&\n"
    "\t\t\t    (ctx->service_ready || info.service_ready)) ? 2 : 0;\n"
)
MAIN_NET_EPON_NEW = (
    "\t\tnet_mode = net_mode_wan_or_pon(ctx,\n"
    "\t\t\t(mpcp_up && (ctx->service_ready || info.service_ready)) ? 2 : 0);\n"
)

MAIN_NET_XGPON = (
    "\tnet_mode = (ctx->channel_available &&\n"
    "\t\t    (ctx->service_ready || info.service_ready)) ? 2 : 0;\n"
)
MAIN_NET_XGPON_NEW = (
    "\tnet_mode = net_mode_wan_or_pon(ctx,\n"
    "\t\t(ctx->channel_available &&\n"
    "\t\t (ctx->service_ready || info.service_ready)) ? 2 : 0);\n"
)

# pollfd array size: add the ubus socket slot.
MAIN_PFDS_OLD = "struct pollfd pfds[3 + ZTE_IPC_MAX_CLIENTS];\n"
MAIN_PFDS_NEW = "struct pollfd pfds[4 + ZTE_IPC_MAX_CLIENTS];\n"

MAIN_SLOT_OLD = "int pon_slot = -1, sock_slot = -1, oam_slot = -1;\n"
MAIN_SLOT_NEW = (
    "int pon_slot = -1, sock_slot = -1, oam_slot = -1, ubus_slot = -1;\n"
)

# pollfd registration: append the ubus socket after the oam_fd slot.
OAM_BLOCK_ANCHOR = (
    "\t\tif (ctx->oam_fd >= 0) {\n"
    "\t\t\toam_slot = (int)nfds;\n"
    "\t\t\tpfds[nfds].fd = ctx->oam_fd;\n"
    "\t\t\tpfds[nfds].events = POLLIN;\n"
    "\t\t\tpfds[nfds].revents = 0;\n"
    "\t\t\tnfds++;\n"
    "\t\t}\n"
)
UBUS_SETUP_BLOCK = OAM_BLOCK_ANCHOR + (
    "\t\tif (ctx->led_net_ubus) {\n"
    "\t\t\tubus_slot = (int)nfds;\n"
    "\t\t\tpfds[nfds].fd = ctx->led_net_ubus->sock.fd;\n"
    "\t\t\tpfds[nfds].events = POLLIN;\n"
    "\t\t\tpfds[nfds].revents = 0;\n"
    "\t\t\tnfds++;\n"
    "\t\t}\n"
)

# dispatch: drain ubus events ahead of the sock slot.
SOCK_DISPATCH_ANCHOR = "\t\tif (sock_slot >= 0) {\n"
UBUS_DISPATCH_BLOCK = (
    "\t\tif (ubus_slot >= 0) {\n"
    "\t\t\tshort rev = pfds[ubus_slot].revents;\n"
    "\n"
    "\t\t\tif (rev & (POLLERR | POLLHUP | POLLNVAL)) {\n"
    "\t\t\t\tubus_free(ctx->led_net_ubus);\n"
    "\t\t\t\tfree(ctx->led_net_sub_wan);\n"
    "\t\t\t\tfree(ctx->led_net_sub_wan6);\n"
    "\t\t\t\tctx->led_net_ubus = NULL;\n"
    "\t\t\t\tctx->led_net_sub_wan = NULL;\n"
    "\t\t\t\tctx->led_net_sub_wan6 = NULL;\n"
    "\t\t\t} else if (rev & POLLIN) {\n"
    "\t\t\t\tubus_handle_event(ctx->led_net_ubus);\n"
    "\t\t\t}\n"
    "\t\t}\n"
    "\n"
) + SOCK_DISPATCH_ANCHOR

# cleanup: release the ubus context before the secure-zero pass.
CLEANUP_ANCHOR = "\tzte_secure_zero(&ctx->cfg, sizeof(ctx->cfg));\n"
CLEANUP_BLOCK = (
    "\tif (ctx->led_net_ubus) {\n"
    "\t\tubus_free(ctx->led_net_ubus);\n"
    "\t\tctx->led_net_ubus = NULL;\n"
    "\t}\n"
    "\tfree(ctx->led_net_sub_wan);\n"
    "\tfree(ctx->led_net_sub_wan6);\n"
    "\tctx->led_net_sub_wan = NULL;\n"
    "\tctx->led_net_sub_wan6 = NULL;\n"
    "\n"
) + CLEANUP_ANCHOR


def patch_main(text: str) -> str:
    text = replace1(text, MAIN_INCLUDE_ANCHOR, MAIN_INCLUDE_ADD, "main includes")
    text = replace1(text, MAIN_INIT_ANCHOR, MAIN_INIT_ADD, "main led init")
    text = replace1(text, HELPER_ANCHOR, HELPER_BLOCK + HELPER_ANCHOR,
                    "insert wan helper block")
    text = replace1(text, MAIN_NET_UPDATE, MAIN_NET_UPDATE_NEW, "update_net net_mode")
    text = replace1(text, MAIN_NET_EPON, MAIN_NET_EPON_NEW, "EPON net_mode")
    text = replace1(text, MAIN_NET_XGPON, MAIN_NET_XGPON_NEW, "XG-PON net_mode")
    text = replace1(text, MAIN_PFDS_OLD, MAIN_PFDS_NEW, "pollfd array size")
    text = replace1(text, MAIN_SLOT_OLD, MAIN_SLOT_NEW, "poll slot var")
    text = replace1(text, OAM_BLOCK_ANCHOR, UBUS_SETUP_BLOCK, "ubus pollfd setup")
    text = replace1(text, SOCK_DISPATCH_ANCHOR, UBUS_DISPATCH_BLOCK, "ubus dispatch")
    text = replace1(text, CLEANUP_ANCHOR, CLEANUP_BLOCK, "ubus cleanup")
    return text


# ---------------------------------------------------------------------------
# Makefiles
# ---------------------------------------------------------------------------

PKG_DEPENDS_OLD = (
    "DEPENDS:=@TARGET_zte +zte-core +kmod-zte-npu-pon +kmod-i2c-gpio +zlib"
)
PKG_DEPENDS_NEW = PKG_DEPENDS_OLD + " +libubox +libubus"

SRC_LINK_OLD = (
    "zte-pond: $(POND_OBJS)\n"
    "\t$(LD_CC) $(LDFLAGS) -o $@ $(POND_OBJS) -lm\n"
)
SRC_LINK_NEW = (
    "zte-pond: $(POND_OBJS)\n"
    "\t$(LD_CC) $(LDFLAGS) -o $@ $(POND_OBJS) -lubox -lubus -lm\n"
)


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    pkg = root / PKG_REL
    if not pkg.is_dir():
        sys.exit(f"[pon-wan-led] package not found: {pkg}")

    header = pkg / "src/zte_pond.h"
    mainc = pkg / "src/main.c"
    makefile = pkg / "Makefile"
    src_makefile = pkg / "src/Makefile"

    t = patch_header(header.read_text(encoding="utf-8"))
    header.write_text(t, encoding="utf-8")

    t = patch_main(mainc.read_text(encoding="utf-8"))
    mainc.write_text(t, encoding="utf-8")

    t = makefile.read_text(encoding="utf-8")
    t = replace1(t, PKG_DEPENDS_OLD, PKG_DEPENDS_NEW, "package DEPENDS")
    makefile.write_text(t, encoding="utf-8")

    t = src_makefile.read_text(encoding="utf-8")
    t = replace1(t, SRC_LINK_OLD, SRC_LINK_NEW, "zte-pond link flags")
    src_makefile.write_text(t, encoding="utf-8")

    print("[pon-wan-led] net LED follows WAN uplink (event-driven, bridge falls back to PON)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
