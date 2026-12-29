#!/usr/bin/env python3
"""
Plan B: extend the native zte-pond daemon so the net (broadband) LED follows
the WAN uplink, event-driven via netifd ubus, with an automatic bridge/
transparent fallback to the PON registration state.

Mode (net LED, role `net`):
  2 = solid : wan / wan6 (or wan_6) online (up, has address)
  1 = blink : pending (dialing) or up without an address yet
  0 = off   : routed uplink down
  -2 bridge/transparent (proto "none", or no wan object) : hand back to PON

The daemon keeps one persistent ubus context, subscribes to the
`network.interface.wan` object and to whichever v6 object exists
(`network.interface.wan6` / `network.interface.wan_6`), and refreshes the
cached state only when an event dirties it. There is no shell polling loop,
no second daemon, and no UCI switch: routed uplink follows WAN, bridged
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
    "\tint8_t led_net_wan_mode;    /* -1 unknown, -2 bridged/transparent, 0 off, 1 dialing, 2 online */\n"
    "\tbool led_net_wan_dirty;     /* netifd event arrived: refresh WAN state once */\n"
    "\tstruct ubus_context *led_net_ubus;\n"
    "\tstruct ubus_subscriber *led_net_sub_wan;\n"
    "\tstruct ubus_subscriber *led_net_sub_wan6;\n"
    "\tbool led_net_sub_wan_ok;    /* wan subscriber currently bound to an object */\n"
    "\tbool led_net_sub_wan6_ok;   /* v6 subscriber currently bound to an object */\n"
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
    "\tctx->led_net_sub_wan_ok = false;\n"
    "\tctx->led_net_sub_wan6_ok = false;\n"
    "\tctx->next_net_resub_ms = 0;\n"
)

HELPER_ANCHOR = "static void pon_leds_update_net(struct zte_pond_ctx *ctx)\n"

HELPER_BLOCK = """\
/*
 * WAN uplink state for the net (broadband) LED. The daemon subscribes to the
 * netifd interface objects and refreshes on their up/down/address events instead
 * of polling on a timer. The IPv4 (`wan`) object and the IPv6 object
 * (`wan6` / `wan_6`) are both considered. A bridged/transparent uplink
 * (proto "none", or no wan object) hands the lamp back to the PON state.
 */
enum { WAN_IF_UP, WAN_IF_PENDING, WAN_IF_V4, WAN_IF_V6, WAN_IF_PROTO, __WAN_IF_MAX };
static const struct blobmsg_policy wan_if_policy[] = {
	[WAN_IF_UP]      = { .name = "up",       .type = BLOBMSG_TYPE_BOOL },
	[WAN_IF_PENDING] = { .name = "pending",  .type = BLOBMSG_TYPE_BOOL },
	[WAN_IF_V4]      = { .name = "ipv4-address", .type = BLOBMSG_TYPE_ARRAY },
	[WAN_IF_V6]      = { .name = "ipv6-address", .type = BLOBMSG_TYPE_ARRAY },
	[WAN_IF_PROTO]   = { .name = "proto",    .type = BLOBMSG_TYPE_STRING },
};

struct wan_if_cb_data {
	bool up;
	bool pending;
	bool v4;
	bool v6;
	char proto[16];
};

static struct zte_pond_ctx *g_led_net_ctx;

static void wan_if_cb(struct ubus_request *req, int type,
		      struct blob_attr *msg)
{
	struct wan_if_cb_data *d = req->priv;
	struct blob_attr *tb[__WAN_IF_MAX];

	(void)type;
	if (!msg || !d)
		return;
	memset(tb, 0, sizeof(tb));
	if (blobmsg_parse(wan_if_policy, __WAN_IF_MAX, tb,
			  blob_data(msg), blob_len(msg)) != 0)
		return;
	if (tb[WAN_IF_UP])
		d->up = blobmsg_get_bool(tb[WAN_IF_UP]);
	if (tb[WAN_IF_PENDING])
		d->pending = blobmsg_get_bool(tb[WAN_IF_PENDING]);
	if (tb[WAN_IF_V4])
		d->v4 = blobmsg_data_len(tb[WAN_IF_V4]) > 0;
	if (tb[WAN_IF_V6])
		d->v6 = blobmsg_data_len(tb[WAN_IF_V6]) > 0;
	if (tb[WAN_IF_PROTO]) {
		const char *p = blobmsg_get_string(tb[WAN_IF_PROTO]);

		strncpy(d->proto, p ? p : "", sizeof(d->proto) - 1);
		d->proto[sizeof(d->proto) - 1] = '\\0';
	}
}

static int wan_if_query(struct ubus_context *ub, const char *obj,
			struct wan_if_cb_data *d)
{
	struct blob_buf b = { 0 };
	uint32_t id = 0;

	memset(d, 0, sizeof(*d));
	blob_buf_init(&b, 0);
	if (ubus_lookup_id(ub, obj, &id) != UBUS_STATUS_OK)
		goto out;
	if (ubus_invoke(ub, id, "status", b.head, wan_if_cb, d, 30) !=
	    UBUS_STATUS_OK)
		goto out;
	blob_buf_free(&b);
	return 0;
out:
	blob_buf_free(&b);
	return -1;
}

/* 2 online, 1 dialing, 0 off, -2 bridged/transparent, -1 query error */
static int wan_if_link_mode(struct zte_pond_ctx *ctx)
{
	struct ubus_context *ub = ctx->led_net_ubus;
	struct wan_if_cb_data wan, v6;
	bool online = false, dialing = false, have_any = false, routed = false;

	if (!ub)
		return -1;

	if (wan_if_query(ub, "network.interface.wan", &wan) == 0) {
		have_any = true;
		if (wan.proto[0] && strcmp(wan.proto, "none") != 0)
			routed = true;
		if (wan.up && wan.v4)
			online = true;
		if (wan.pending)
			dialing = true;
	}
	/* DHCPv6/IPoE/static IPv6 may expose either the standard `wan6`
	 * object or the vendor `wan_6` one; merge whichever exists. */
	if (wan_if_query(ub, "network.interface.wan6", &v6) != 0)
		wan_if_query(ub, "network.interface.wan_6", &v6);
	if (v6.up || v6.pending || v6.proto[0]) {
		have_any = true;
		if (v6.proto[0] && strcmp(v6.proto, "none") != 0)
			routed = true;
		if (v6.up && v6.v6)
			online = true;
		if (v6.pending)
			dialing = true;
	}
	if (!have_any || !routed)
		return -2;
	return online ? 2 : dialing ? 1 : 0;
}

static int led_net_wan_cb(struct ubus_context *ub, struct ubus_object *obj,
			  struct ubus_request_data *req, const char *type,
			  struct blob_attr *msg)
{
	(void)ub; (void)obj; (void)req; (void)type; (void)msg;
	if (g_led_net_ctx)
		g_led_net_ctx->led_net_wan_dirty = true;
	return 0;
}

static void led_net_wan_remove_cb(struct ubus_context *ub,
				  struct ubus_subscriber *sub, uint32_t id)
{
	(void)ub; (void)id;
	if (!g_led_net_ctx || !sub)
		return;
	if (sub == g_led_net_ctx->led_net_sub_wan)
		g_led_net_ctx->led_net_sub_wan_ok = false;
	else if (sub == g_led_net_ctx->led_net_sub_wan6)
		g_led_net_ctx->led_net_sub_wan6_ok = false;
	g_led_net_ctx->led_net_wan_dirty = true;
}

static bool led_net_sub_add_object(struct ubus_context *ub,
				   struct ubus_subscriber *sub,
				   const char *obj)
{
	uint32_t id;

	if (ubus_lookup_id(ub, obj, &id) != UBUS_STATUS_OK)
		return false;
	return ubus_subscribe(ub, sub, id) == UBUS_STATUS_OK;
}

static bool led_net_sub_setup(struct ubus_context *ub,
			      struct ubus_subscriber **subp, bool *ok,
			      const char *const *objs, size_t n)
{
	struct ubus_subscriber *sub;
	size_t i, hits = 0;

	*ok = false;
	if (*subp) {
		ubus_unregister_subscriber(ub, *subp);
		free(*subp);
		*subp = NULL;
	}
	sub = calloc(1, sizeof(*sub));
	if (!sub)
		return false;
	sub->cb = led_net_wan_cb;
	sub->remove_cb = led_net_wan_remove_cb;
	if (ubus_register_subscriber(ub, sub) != UBUS_STATUS_OK) {
		free(sub);
		return false;
	}
	for (i = 0; i < n; i++)
		if (led_net_sub_add_object(ub, sub, objs[i]))
			hits++;
	if (!hits) {
		ubus_unregister_subscriber(ub, sub);
		free(sub);
		return false;
	}
	*subp = sub;
	*ok = true;
	return true;
}

static void led_net_teardown(struct zte_pond_ctx *ctx)
{
	if (ctx->led_net_ubus) {
		if (ctx->led_net_sub_wan) {
			ubus_unregister_subscriber(ctx->led_net_ubus,
						   ctx->led_net_sub_wan);
			free(ctx->led_net_sub_wan);
		}
		if (ctx->led_net_sub_wan6) {
			ubus_unregister_subscriber(ctx->led_net_ubus,
						   ctx->led_net_sub_wan6);
			free(ctx->led_net_sub_wan6);
		}
		ubus_free(ctx->led_net_ubus);
	}
	ctx->led_net_ubus = NULL;
	ctx->led_net_sub_wan = NULL;
	ctx->led_net_sub_wan6 = NULL;
	ctx->led_net_sub_wan_ok = false;
	ctx->led_net_sub_wan6_ok = false;
}

static void led_net_ubus_setup(struct zte_pond_ctx *ctx)
{
	static const char *wan_objs[] = { "network.interface.wan" };
	static const char *wan6_objs[] = { "network.interface.wan6",
					   "network.interface.wan_6" };
	struct ubus_context *ub;

	if (ctx->led_net_ubus)
		return;
	ub = ubus_connect(NULL);
	if (!ub)
		return;
	ctx->led_net_ubus = ub;
	g_led_net_ctx = ctx;
	led_net_sub_setup(ub, &ctx->led_net_sub_wan,
			  &ctx->led_net_sub_wan_ok, wan_objs, 1);
	led_net_sub_setup(ub, &ctx->led_net_sub_wan6,
			  &ctx->led_net_sub_wan6_ok, wan6_objs, 2);
	ctx->led_net_wan_dirty = true;
}

static int net_mode_wan_or_pon(struct zte_pond_ctx *ctx, int8_t pon_net_mode)
{
	int w;
	uint64_t now;

	now = zte_mono_ms();
	if (!ctx->led_net_ubus && now >= ctx->next_net_resub_ms) {
		ctx->next_net_resub_ms = now + 10000ULL;
		led_net_ubus_setup(ctx);
	}
	if (!ctx->led_net_ubus)
		return pon_net_mode;

	/* Connected but at least one interface object is unbound yet (netifd
	 * not up, or a subscribed object was removed): retry the subscription
	 * on the same slow timer instead of reconnecting each pass. */
	if (!ctx->led_net_sub_wan_ok || !ctx->led_net_sub_wan6_ok) {
		if (now >= ctx->next_net_resub_ms) {
			ctx->next_net_resub_ms = now + 10000ULL;
			led_net_teardown(ctx);
			led_net_ubus_setup(ctx);
		}
		if (!ctx->led_net_ubus)
			return pon_net_mode;
	}

	if (ctx->led_net_wan_dirty) {
		ctx->led_net_wan_dirty = false;
		w = wan_if_link_mode(ctx);
		if (w == -2) {          /* bridged/transparent: keep the PON state */
			ctx->led_net_wan_mode = -2;
			return pon_net_mode;
		}
		if (w >= 0)
			ctx->led_net_wan_mode = w;
	}
	if (ctx->led_net_wan_mode < 0)
		return pon_net_mode;
	return ctx->led_net_wan_mode;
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
    "\t\t\t\tled_net_teardown(ctx);\n"
    "\t\t\t} else if (rev & POLLIN) {\n"
    "\t\t\t\tubus_handle_event(ctx->led_net_ubus);\n"
    "\t\t\t}\n"
    "\t\t}\n"
    "\n"
) + SOCK_DISPATCH_ANCHOR

# cleanup: release the ubus context before the secure-zero pass.
CLEANUP_ANCHOR = "\tzte_secure_zero(&ctx->cfg, sizeof(ctx->cfg));\n"
CLEANUP_BLOCK = (
    "\tled_net_teardown(ctx);\n"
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
