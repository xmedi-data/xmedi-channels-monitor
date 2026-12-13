#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频号作品监控主程序。

用法：
    python monitor.py              # 持续运行，按配置间隔轮询
    python monitor.py --once       # 只跑一轮（适合 cron / 计划任务）
    python monitor.py --search 关键词     # 按关键词搜视频号，列出候选 channel_id
    python monitor.py --resolve 短链    # 用分享短链 / sph 短号解析 channel_id
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import yaml

from notify import format_feed_text, notify
from storage import Storage
from xmedi_client import XmediClient, XmediError

log = logging.getLogger("monitor")


def load_config(path: str) -> dict:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or not cfg.get("channels"):
        raise SystemExit("配置文件缺少 channels 列表，请参考 config.example.yaml")
    return cfg


def search_channels(client: XmediClient, keyword: str) -> None:
    """按关键词搜视频号，列出候选的昵称和 channel_id，由人工挑选后填进配置。"""
    data, meta = client.search_channels(keyword)
    items = data.get("items") or []
    if not items:
        print(f"没有搜到与「{keyword}」相关的视频号")
        return
    print(f"「{keyword}」搜索结果（cost_fen={meta.get('cost_fen')}）：")
    for i, it in enumerate(items, 1):
        print(f"  {i:>2}. {it.get('nickname') or '(无昵称)'}")
        print(f"      channel_id = {it.get('channel_id')}")
    print("昵称可能重名，确认是目标账号后，把 channel_id 填入 config.yaml 的 channels 列表。")


def resolve_channel(client: XmediClient, value: str) -> None:
    """用分享短链、sph 短号或 finder username 解析视频号，打印 channel_id。"""
    value = value.strip()
    if value.startswith(("http://", "https://")):
        data, meta = client.resolve_channel(url=value)
    elif value.endswith("@finder"):
        data, meta = client.resolve_channel(username=value)
    elif value.startswith("sph"):
        data, meta = client.resolve_channel(channel_id=value)
    else:
        raise XmediError(
            "VALIDATION_ERROR",
            "--resolve 只接受分享短链、sph 短号或 v2_…@finder；按昵称找号请用 --search",
        )
    channel_id = data.get("channel_id") or ""
    if not channel_id:
        print(f"未能解析「{value}」，返回：{data}")
        return
    print(f"解析结果（cost_fen={meta.get('cost_fen')}）：")
    print(f"  nickname   = {data.get('nickname') or ''}")
    print(f"  channel_id = {channel_id}")
    print("把 channel_id 填入 config.yaml 的 channels 列表即可。")


def item_metrics(item: dict) -> dict:
    """从列表项提取互动数。feeds/list 已直接返回 like/comment/fav/forward 四个字段，
    实测（2026-12-13）与 feeds/metrics 逐条拉取的数值一致，因此不再逐条补查。"""
    return {
        k: item[k]
        for k in ("like_num", "comment_num", "fav_num", "forward_num")
        if item.get(k) is not None
    }


def check_channel(client: XmediClient, storage: Storage, channel: dict, cfg: dict) -> dict:
    """检查单个视频号，返回 {new: 新作品数, cost: 本轮费用(分)}。余额不足时抛 XmediError 中断。

    处理顺序：先落库 → 最后通知。互动数直接来自作品列表，不需要逐条额外调用。"""
    channel_id = channel.get("channel_id")
    if not channel_id:
        raise XmediError("VALIDATION_ERROR", "channels 列表中缺少 channel_id")
    if cfg.get("fetch_metrics"):
        log.info("feeds/list 已返回互动数，fetch_metrics 配置不再需要，已忽略逐条补查")
    name = channel.get("name") or channel_id
    data, meta = client.channel_feeds(channel_id)
    cost = meta.get("cost_fen") or 0
    items = data.get("items") or []
    seen = storage.seen_keys(channel_id)
    new_items = [it for it in items if storage.feed_key(it) and storage.feed_key(it) not in seen]

    notify_cfg = cfg.get("notify") or {}

    # 第一步：新作品先落库。此后任何环节出问题，作品都已在库里，不会丢。
    inserted_items = []
    for item in new_items:
        if storage.insert_feed(channel_id, item, metrics=item_metrics(item)):
            inserted_items.append(item)

    if new_items:
        log.info("「%s」发现 %d 条新作品", name, len(new_items))
    else:
        log.info("「%s」无新作品（检查 %d 条）", name, len(items))

    # 第二步：通知。作品已落库，通知失败只影响提醒，不影响归档。
    for item in inserted_items:
        feed_id = storage.feed_key(item)
        title = f"视频号更新：{item.get('title') or '(无标题)'}"
        text = format_feed_text(name, item, item_metrics(item))
        print("\n" + text + "\n")
        if notify_cfg:
            # notified=1 表示通知流程已执行；notify 内部失败只记日志不报错，不代表送达
            notify(notify_cfg, title, text)
            storage.mark_notified(channel_id, feed_id)
    return {"new": len(inserted_items), "cost": cost}


def run_once(client: XmediClient, storage: Storage, cfg: dict) -> dict:
    total = {"new": 0, "cost": 0, "errors": 0}
    for channel in cfg["channels"]:
        try:
            result = check_channel(client, storage, channel, cfg)
            total["new"] += result["new"]
            total["cost"] += result["cost"]
        except XmediError as exc:
            if exc.error_code == "INSUFFICIENT_BALANCE":
                log.error("余额不足，监控停止。请到 https://www.xmedi.cn/console 充值")
                raise SystemExit(2)
            total["errors"] += 1
            log.warning("「%s」检查失败（%s）：%s", channel.get("name") or channel.get("channel_id"), exc.error_code, exc.message)
        except Exception as exc:  # noqa: BLE001 - 单账号失败不影响其他账号
            total["errors"] += 1
            log.exception("「%s」检查异常：%s", channel.get("name") or channel.get("channel_id"), exc)
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="视频号作品监控（基于极媒数据 API）")
    parser.add_argument("--config", default="config.yaml", help="配置文件路径")
    parser.add_argument("--once", action="store_true", help="只跑一轮，适合 cron/计划任务")
    parser.add_argument("--search", metavar="关键词", help="按关键词搜视频号，列出候选 channel_id")
    parser.add_argument("--resolve", metavar="短链或ID", help="用分享短链 / sph 短号 / v2_…@finder 解析 channel_id")
    parser.add_argument("--db", default="monitor.db", help="SQLite 数据库路径")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    client = XmediClient()
    if args.search or args.resolve:
        try:
            if args.search:
                search_channels(client, args.search)
            else:
                resolve_channel(client, args.resolve)
        except XmediError as exc:
            sys.exit(f"查询失败（{exc.error_code}）：{exc.message}")
        return

    cfg = load_config(args.config)
    storage = Storage(args.db)
    interval = int(cfg.get("interval_minutes", 30)) * 60

    data, _ = client.balance()
    log.info("账户余额：%s 分", data.get("balance_fen", "未知"))

    if args.once:
        total = run_once(client, storage, cfg)
        log.info("本轮完成：新作品 %d 条，费用 %s 分，错误 %d 个", total["new"], total["cost"], total["errors"])
        return

    log.info("开始持续监控 %d 个视频号，每 %d 分钟一轮", len(cfg["channels"]), interval // 60)
    while True:
        total = run_once(client, storage, cfg)
        log.info("本轮完成：新作品 %d 条，费用 %s 分，错误 %d 个", total["new"], total["cost"], total["errors"])
        time.sleep(interval)


if __name__ == "__main__":
    main()
