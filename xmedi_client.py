#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极媒数据开放 API 客户端（零第三方依赖，仅标准库）。

接口文档：https://www.xmedi.cn/docs
认证方式：请求头 X-XMEDI-Key，Key 在 https://www.xmedi.cn/console 创建。
计费规则：业务成功（code=0）才扣费，失败不扣费；费用见响应 meta.cost_fen（单位：分）。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://api.xmedi.cn/api/v1"
KEY_HEADER = "X-XMEDI-Key"


class XmediError(Exception):
    """API 调用失败。error_code 为平台错误码，如 INSUFFICIENT_BALANCE。"""

    def __init__(self, error_code: str, message: str, meta: dict | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.meta = meta or {}


class XmediClient:
    def __init__(self, api_key: str | None = None, base_url: str | None = None, timeout: int = 60) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("XMEDI_API_KEY", "")
        self.base_url = (base_url or os.environ.get("XMEDI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout

    def post(self, path: str, body: dict) -> tuple[dict, dict]:
        """POST 调用数据接口，返回 (data, meta)。失败抛 XmediError。"""
        return self._request("POST", path, body)

    def get(self, path: str) -> tuple[dict, dict]:
        return self._request("GET", path, None)

    def _request(self, method: str, path: str, body: dict | None) -> tuple[dict, dict]:
        if not self.api_key:
            raise XmediError(
                "MISSING_API_KEY",
                "未设置 XMEDI_API_KEY。请到 https://www.xmedi.cn/console 创建 API Key",
            )
        url = self.base_url + path
        headers = {KEY_HEADER: self.api_key, "Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                raise XmediError(f"HTTP_{exc.code}", f"HTTP {exc.code} 且响应不是 JSON") from exc
        except urllib.error.URLError as exc:
            raise XmediError("NETWORK_ERROR", f"网络错误：{exc.reason}") from exc

        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        code = payload.get("code", 0)
        if code not in (0, "0"):
            raise XmediError(
                str(payload.get("error_code") or "UNKNOWN_ERROR"),
                str(payload.get("message") or "调用失败"),
                meta,
            )
        return payload.get("data") or {}, meta

    # ---- 视频号接口 ----

    def search_channels(self, keyword: str, page: int = 1) -> tuple[dict, dict]:
        """按关键词搜索视频号，返回 items[].channel_id / nickname。接口：wechat.channels.search"""
        if not keyword:
            raise XmediError("VALIDATION_ERROR", "keyword 必填")
        return self.post("/wechat/channels/search", {"keyword": keyword, "page": page})

    def resolve_channel(self, channel_id: str = "", username: str = "", url: str = "") -> tuple[dict, dict]:
        """按 sph 短号 / finder username / 分享短链解析视频号，返回 channel_id（finder username）和昵称。
        接口：wechat.channels.resolve。channel_id（sph 开头）/ username（v2_…@finder）/ url 三选一；
        该接口不支持按昵称反查，昵称请用 search_channels。"""
        body = {k: v for k, v in {"channel_id": channel_id, "username": username, "url": url}.items() if v}
        if len(body) != 1:
            raise XmediError("VALIDATION_ERROR", "channel_id / username / url 必须且只能提供一个")
        return self.post("/wechat/channels/resolve", body)

    def channel_profile(self, channel_id: str) -> tuple[dict, dict]:
        """视频号账号信息。接口：wechat.channels.profile"""
        if not channel_id:
            raise XmediError("VALIDATION_ERROR", "channel_id 必填")
        return self.post("/wechat/channels/profile", {"channel_id": channel_id})

    def channel_feeds(self, channel_id: str, cursor: str | None = None) -> tuple[dict, dict]:
        """视频号作品列表。接口：wechat.channels.feeds。游标分页：首页不传 cursor，之后回传响应的 next_cursor 直到 has_more=false"""
        if not channel_id:
            raise XmediError("VALIDATION_ERROR", "channel_id 必填")
        body = {"channel_id": channel_id}
        if cursor:
            body["cursor"] = cursor
        return self.post("/wechat/channels/feeds/list", body)

    def feed_metrics(self, feed_id: str) -> tuple[dict, dict]:
        """视频号作品数据（read_num / like_num）。接口：wechat.channels.feeds.metrics"""
        if not feed_id:
            raise XmediError("VALIDATION_ERROR", "feed_id 必填")
        return self.post("/wechat/channels/feeds/metrics", {"feed_id": feed_id})

    def balance(self) -> tuple[dict, dict]:
        """账户余额，不扣费。接口：account.balance"""
        return self.get("/account/balance")
