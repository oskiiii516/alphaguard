"""Unified multi-channel mobile push notifier (Feishu, WeCom, DingTalk, ServerChan, PushPlus + Dry-Run)."""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from typing import Any

import requests

from core.discipline.rules import DisciplineAlert, PatrolReport, assert_no_forbidden_phrases


@dataclass
class PushResult:
    """Delivery report across configured notification channels."""

    title: str
    markdown_body: str
    dry_run: bool
    channels_attempted: list[str] = field(default_factory=list)
    channels_succeeded: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.dry_run or (len(self.channels_succeeded) > 0 and len(self.errors) == 0)


class PushNotifier:
    """Multi-channel Markdown push dispatcher auto-configured via `.env`."""

    def __init__(self, timeout_sec: float = 10.0) -> None:
        self.timeout_sec = timeout_sec
        self.feishu_url = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
        self.wecom_url = os.getenv("WECOM_WEBHOOK_URL", "").strip()
        self.dingtalk_url = os.getenv("DINGTALK_WEBHOOK_URL", "").strip()
        self.serverchan_key = os.getenv("SERVERCHAN_SENDKEY", "").strip()
        self.pushplus_token = os.getenv("PUSHPLUS_TOKEN", "").strip()

    def configured_channels(self) -> list[str]:
        channels: list[str] = []
        if self.feishu_url:
            channels.append("feishu")
        if self.wecom_url:
            channels.append("wecom")
        if self.dingtalk_url:
            channels.append("dingtalk")
        if self.serverchan_key:
            channels.append("serverchan")
        if self.pushplus_token:
            channels.append("pushplus")
        return channels

    # ------------------------------------------------------------------
    # Markdown Report Composers (Strict Priority Top-Pinning)
    # ------------------------------------------------------------------
    @staticmethod
    def format_patrol_markdown(
        report: PatrolReport,
        ai_daily_section: str = "",
    ) -> tuple[str, str]:
        """Format risk-control alerts with strict priority ordering:
        [紧急止损告警] > [破位防守/移动止盈] > [分批止盈提醒] > [盘后初筛与AI排雷日报].
        """
        alerts = sorted(report.alerts_to_push, key=lambda a: (-a.priority, a.symbol))
        critical_cnt = sum(1 for a in alerts if a.severity == "CRITICAL")
        high_cnt = sum(1 for a in alerts if a.severity == "HIGH")
        med_cnt = sum(1 for a in alerts if a.severity == "MEDIUM")

        if critical_cnt > 0:
            headline = f"🚨 AlphaGuard 紧急风控告警 ({report.patrol_date}) | {critical_cnt}只触及硬止损！"
        elif high_cnt > 0:
            headline = f"⚠️ AlphaGuard 纪律防守提醒 ({report.patrol_date}) | {high_cnt}项破位/移动止盈"
        elif med_cnt > 0:
            headline = f"🎯 AlphaGuard 分批止盈提醒 ({report.patrol_date}) | {med_cnt}项达标"
        else:
            headline = f"✅ AlphaGuard 每日纪律巡检日报 ({report.patrol_date})"

        lines: list[str] = [
            f"# {headline}",
            f"> 巡检日期：`{report.patrol_date}` | 监控标的：`{len(report.snapshots)}` 只 | "
            f"本次新增推送：`{len(alerts)}` 条 | 同日去重拦截：`{len(report.suppressed_alerts)}` 条",
            "",
        ]

        groups = [
            ("CRITICAL", "## 🔴 一、【最高优先级 · 紧急硬止损告警】（必须无条件执行）"),
            ("HIGH", "## 🟠 二、【趋势破位防守 & 移动止盈保护】"),
            ("MEDIUM", "## 🟢 三、【分批止盈阶梯提醒】"),
            ("LOW", "## 🔵 四、【观察池异动跟踪】"),
        ]

        for sev_key, section_header in groups:
            sec_alerts = [a for a in alerts if a.severity == sev_key]
            if not sec_alerts:
                continue
            lines.append(section_header)
            for idx, item in enumerate(sec_alerts, start=1):
                lines.append(f"### {idx}. {item.title}")
                lines.append(item.message)
                lines.append("")

        if not alerts:
            lines.append("## ✅ 今日无新增未推送风控告警")
            if report.suppressed_alerts:
                sup_syms = ", ".join(f"{a.name or a.symbol}({a.severity})" for a in report.suppressed_alerts)
                lines.append(f"- 今日早些时候已推送并自动去重免打扰：`{sup_syms}`")
            lines.append("")

        # Portfolio safety cushion overview table
        if report.snapshots:
            lines.append("## 📋 持仓安全垫快照")
            for s in report.snapshots:
                if s.card.pool_type != "HOLDING":
                    continue
                cushion_str = (
                    f"安全垫 `{s.safety_cushion_pct:+.2f}%`"
                    if s.safety_cushion_pct is not None
                    else "未设止损"
                )
                lines.append(
                    f"- **{s.card.name or s.card.symbol} (`{s.card.symbol}`)**：现价 `{s.latest_price:.2f}` "
                    f"| 浮盈亏 `{s.pnl_pct:+.2f}%` | 硬止损 `{s.effective_stop_price or 0:.2f}` ({cushion_str})"
                )
            lines.append("")

        if ai_daily_section.strip():
            lines.append("---")
            lines.append(ai_daily_section.strip())
            lines.append("")

        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f"---\n*AlphaGuard 纪律执行官 · 生成于 {now_str} · 计划你的交易，交易你的计划*")
        body = assert_no_forbidden_phrases("\n".join(lines))
        return headline, body

    # ------------------------------------------------------------------
    # Multi-Channel Dispatcher
    # ------------------------------------------------------------------
    def send_markdown(
        self,
        title: str,
        markdown_body: str,
        dry_run: bool = False,
        print_preview: bool = True,
    ) -> PushResult:
        """Send Markdown notification to all configured channels, or preview in terminal if dry-run/unconfigured."""
        assert_no_forbidden_phrases(markdown_body)
        channels = self.configured_channels()
        effective_dry_run = dry_run or (len(channels) == 0)

        if effective_dry_run:
            if print_preview:
                mode_tag = "DRY-RUN 显式演练" if dry_run else "未配置 Webhook 自动 Dry-Run 预览"
                print("\n" + "━" * 78)
                print(f"📱 [手机推送 Markdown 预览 | {mode_tag}]")
                print("━" * 78)
                print(markdown_body)
                print("━" * 78 + "\n")
            return PushResult(
                title=title,
                markdown_body=markdown_body,
                dry_run=True,
                channels_attempted=[],
                channels_succeeded=[],
            )

        res = PushResult(
            title=title,
            markdown_body=markdown_body,
            dry_run=False,
            channels_attempted=list(channels),
        )

        for ch in channels:
            try:
                if ch == "feishu":
                    self._send_feishu(title, markdown_body)
                elif ch == "wecom":
                    self._send_wecom(markdown_body)
                elif ch == "dingtalk":
                    self._send_dingtalk(title, markdown_body)
                elif ch == "serverchan":
                    self._send_serverchan(title, markdown_body)
                elif ch == "pushplus":
                    self._send_pushplus(title, markdown_body)
                res.channels_succeeded.append(ch)
            except Exception as exc:
                res.errors[ch] = str(exc)

        return res

    def _send_feishu(self, title: str, md: str) -> None:
        header_color = "red" if "🚨" in title or "紧急" in title else ("orange" if "⚠️" in title else "blue")
        payload: dict[str, Any] = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": header_color,
                },
                "elements": [{"tag": "markdown", "content": md}],
            },
        }
        resp = requests.post(self.feishu_url, json=payload, timeout=self.timeout_sec)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code", 0) != 0:
            raise RuntimeError(f"飞书返回错误: {data}")

    def _send_wecom(self, md: str) -> None:
        payload = {"msgtype": "markdown", "markdown": {"content": md[:4000]}}
        resp = requests.post(self.wecom_url, json=payload, timeout=self.timeout_sec)
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode", 0) != 0:
            raise RuntimeError(f"企业微信返回错误: {data}")

    def _send_dingtalk(self, title: str, md: str) -> None:
        payload = {"msgtype": "markdown", "markdown": {"title": title, "text": md}}
        resp = requests.post(self.dingtalk_url, json=payload, timeout=self.timeout_sec)
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode", 0) != 0:
            raise RuntimeError(f"钉钉返回错误: {data}")

    def _send_serverchan(self, title: str, md: str) -> None:
        if self.serverchan_key.startswith("http"):
            url = self.serverchan_key
        else:
            url = f"https://sctapi.ftqq.com/{self.serverchan_key}.send"
        resp = requests.post(url, data={"title": title[:100], "desp": md}, timeout=self.timeout_sec)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code", 0) != 0:
            raise RuntimeError(f"Server酱返回错误: {data}")

    def _send_pushplus(self, title: str, md: str) -> None:
        resp = requests.post(
            "https://www.pushplus.plus/send",
            json={
                "token": self.pushplus_token,
                "title": title[:100],
                "content": md,
                "template": "markdown",
            },
            timeout=self.timeout_sec,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("code", 200) != 200:
            raise RuntimeError(f"PushPlus返回错误: {data}")
