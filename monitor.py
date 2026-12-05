#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频号作品监控主程序。

用法：
    python monitor.py              # 持续运行，按配置间隔轮询
    python monitor.py --once       # 只跑一轮（适合 cron / 计划任务）
    python monitor.py --resolve    # 交互式：按昵称解析视频号 channel_id，辅助填写配置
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


def resolve_channel(client: XmediClient, nickname: str) -> None:
    """按昵称解析视频号，打印 channel_id（finder username），方便复制进配置文件。"""
    data, meta = client.resolve_channel(nickname=nickname)
    channel_id = data.get("channel_id") or data.get("username") or ""
    if not channel_id:
        print(f"未能解析「{nickname}」，返回：{data}")
        return
    print(f"「{nickname}」解析结果（cost_fen={meta.get('cost_fen')}）：")
    print(f"  channel_id = {channel_id}")
    for key in ("nickname", "signature", "fans_num"):
        if data.get(key) not in (None, ""):
            print(f"  {key} = {data[key]}")
    print("把 channel_id 填入 config.yaml 的 channels 列表即可。")


def check_channel(client: XmediClient, storage: Storage, channel: dict, cfg: dict) -> dict:
    """检查单个视频号，返回 {new: 新作品数, cost: 本轮费用(分)}。余额不足时抛 XmediError 中断。"""
    channel_id = channel.get("channel_id")
    if not channel_id:
        raise XmediError("VALIDATION_ERROR", "channels 列表中缺少 channel_id")
    name = channel.get("name") or channel_id
    data, meta = client.channel_feeds(channel_id, page=1)
    cost = meta.get("cost_fen") or 0
    items = data.get("items") or []
    seen = storage.seen_keys(channel_id)
    new_items = [it for it in items if storage.feed_key(it) and storage.feed_key(it) not in seen]
    if not new_items:
        log.info("「%s」无新作品（检查 %d 条）", name, len(items))
        return {"new": 0, "cost": cost}

    log.info("「%s」发现 %d 条新作品", name, len(new_items))
    fetch_metrics = cfg.get("fetch_metrics", False)
    notify_cfg = cfg.get("notify") or {}
    for item in new_items:
        metrics = None
        feed_id = storage.feed_key(item)
        if fetch_metrics and feed_id:
            try:
                metrics, m2 = client.feed_metrics(feed_id)
                cost += m2.get("cost_fen") or 0
            except XmediError as exc:
                if exc.error_code == "INSUFFICIENT_BALANCE":
                    raise
                log.warning("获取作品数据失败（%s）：%s", exc.error_code, exc.message)
        inserted = storage.insert_feed(channel_id, item, metrics=metrics)
        if not inserted:
            continue
        title = f"视频号更新：{item.get('title') or '(无标题)'}"
        text = format_feed_text(name, item, metrics)
        print("\n" + text + "\n")
        if notify_cfg:
            notify(notify_cfg, title, text)
            storage.mark_notified(channel_id, feed_id)
    return {"new": len(new_items), "cost": cost}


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
    parser.add_argument("--resolve", metavar="昵称", help="按昵称解析视频号 channel_id，辅助填写配置")
    parser.add_argument("--db", default="monitor.db", help="SQLite 数据库路径")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    client = XmediClient()
    if args.resolve:
        try:
            resolve_channel(client, args.resolve)
        except XmediError as exc:
            sys.exit(f"解析失败（{exc.error_code}）：{exc.message}")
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
