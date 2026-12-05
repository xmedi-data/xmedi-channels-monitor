#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SQLite 归档存储：去重 + 作品存档。零配置，单文件数据库。"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key TEXT NOT NULL,       -- 监控配置里的视频号标识（channel_id）
    feed_key TEXT NOT NULL,          -- 作品唯一键：feed_id（object_id）
    title TEXT,
    feed_json TEXT,                  -- feeds/list 中该作品的原始返回
    metrics_json TEXT,               -- wechat.channels.feeds.metrics 原始返回（可选）
    first_seen_at INTEGER NOT NULL,  -- 首次发现时间戳
    notified INTEGER NOT NULL DEFAULT 0,
    UNIQUE(channel_key, feed_key)
);
CREATE INDEX IF NOT EXISTS idx_feeds_channel ON feeds(channel_key, first_seen_at);
"""


class Storage:
    def __init__(self, db_path: str | Path = "monitor.db") -> None:
        self.db_path = str(db_path)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def feed_key(item: dict) -> str:
        """作品唯一键：feed_id（object_id 数字）。"""
        return str(item.get("feed_id") or item.get("object_id") or "")

    def seen_keys(self, channel_key: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT feed_key FROM feeds WHERE channel_key = ?", (channel_key,)
        ).fetchall()
        return {r["feed_key"] for r in rows}

    def insert_feed(
        self,
        channel_key: str,
        item: dict,
        metrics: dict | None = None,
    ) -> bool:
        """归档新作品。已存在返回 False。"""
        import json

        key = self.feed_key(item)
        if not key:
            return False
        try:
            self._conn.execute(
                """INSERT INTO feeds
                   (channel_key, feed_key, title, feed_json, metrics_json, first_seen_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    channel_key,
                    key,
                    item.get("title") or "",
                    json.dumps(item, ensure_ascii=False),
                    json.dumps(metrics, ensure_ascii=False) if metrics else None,
                    int(time.time()),
                ),
            )
            self._conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def mark_notified(self, channel_key: str, feed_key: str) -> None:
        self._conn.execute(
            "UPDATE feeds SET notified = 1 WHERE channel_key = ? AND feed_key = ?",
            (channel_key, feed_key),
        )
        self._conn.commit()

    def stats(self) -> dict:
        row = self._conn.execute(
            "SELECT COUNT(*) AS total, COUNT(DISTINCT channel_key) AS channels FROM feeds"
        ).fetchone()
        return {"total_feeds": row["total"], "channels": row["channels"]}
