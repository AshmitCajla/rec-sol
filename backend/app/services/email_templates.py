"""HTML email templates (inline styles, table layout, works in Gmail/Outlook/Apple Mail; 600px max, fluid on
phones). Every dynamic value is HTML-escaped. The literal `{link}` placeholder is substituted at hand-off with the
live URL, so stored bodies never contain working credentials."""
from __future__ import annotations

from datetime import datetime
from html import escape

BRAND = "#0f172a"
ACCENT = "#2563eb"
MUTED = "#64748b"


def _e(v) -> str:
    return escape("" if v is None else str(v), quote=True)


def _shell(preheader: str, body: str, footer: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{_e(preheader)}</title></head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:{BRAND};">
<span style="display:none;max-height:0;overflow:hidden;opacity:0">{_e(preheader)}</span>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f5f9;padding:24px 12px;">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
<tr><td style="padding:20px 28px;background:{BRAND};color:#fff;font-weight:600;font-size:15px;letter-spacing:.2px;">Rec-sol</td></tr>
<tr><td style="padding:28px;font-size:15px;line-height:1.6;">{body}</td></tr>
<tr><td style="padding:18px 28px;background:#f8fafc;color:{MUTED};font-size:12px;line-height:1.5;border-top:1px solid #e2e8f0;">{footer}</td></tr>
</table></td></tr></table></body></html>"""


def _button(label: str) -> str:
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:24px 0;"><tr>'
            f'<td style="border-radius:8px;background:{ACCENT};"><a href="{{link}}" '
            f'style="display:inline-block;padding:13px 24px;color:#fff;text-decoration:none;font-weight:600;'
            f'font-size:15px;">{_e(label)}</a></td></tr></table>'
            f'<p style="font-size:12px;color:{MUTED};word-break:break-all;">If the button does not work, copy this '
            f'link into your browser: {{link}}</p>')


def _rows(items: list[tuple[str, str]]) -> str:
    cells = "".join(
        f'<tr><td style="padding:6px 12px 6px 0;color:{MUTED};font-size:13px;white-space:nowrap;vertical-align:top;">'
        f'{_e(k)}</td><td style="padding:6px 0;font-size:14px;">{_e(v)}</td></tr>' for k, v in items)
    return f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 4px;">{cells}</table>'


def requirements_list(proctoring_mode: str, accommodation: bool = False) -> list[str]:
    reqs = ["A quiet place and about the interview's length without interruptions",
            "A recent Chrome, Edge or Firefox browser on a laptop or desktop (phones work but are not recommended)",
            "A working microphone (spoken answers; typing is available as a fallback)",
            "A stable internet connection"]
    if not accommodation and proctoring_mode in ("standard", "strict"):
        reqs.insert(3, "A working camera")
    if not accommodation and proctoring_mode == "strict":
        reqs.insert(4, "Sharing your entire screen for the duration of the interview (desktop browser required)")
    return reqs


def recorded_streams(proctoring_mode: str, recording_enabled: bool, accommodation: bool = False) -> list[str]:
    if not recording_enabled:
        return []
    streams = ["your microphone audio and the interviewer's voice"]
    if not accommodation and proctoring_mode in ("standard", "strict"):
        streams.insert(0, "your camera video")
    if not accommodation and proctoring_mode == "strict":
        streams.append("your shared screen")
    return streams


def invitation(*, candidate_name: str, role: str, company: str | None, minutes: int, expires: datetime,
               deadline: datetime | None, proctoring_mode: str, recording_enabled: bool, retention_days: int,
               support_email: str | None, reminder: bool = False, scheduled_for: datetime | None = None
               ) -> tuple[str, str, str]:
    """(subject, text, html) for a candidate invitation or reminder."""
    at = f" at {company}" if company else ""
    subject = f"{'Reminder: y' if reminder else 'Y'}our first-round interview for {role}{at}"
    closes = min([d for d in (expires, deadline) if d is not None])
    streams = recorded_streams(proctoring_mode, recording_enabled)
    reqs = requirements_list(proctoring_mode)
    privacy = (f"With your consent, the session records {', '.join(streams)}. Recordings are seen only by the hiring "
               f"team for this role and are deleted automatically after {retention_days} days. They are never used "
               f"for advertising or to train AI models. You can decline, or stop at any time."
               if streams else "Your spoken answers are transcribed to text; no video or audio recording is kept.")
    when = f"Scheduled for {scheduled_for:%d %b %Y, %H:%M} UTC. " if scheduled_for else ""
    support = (f"Questions or need an adjustment (for example extra time or no camera)? Contact {support_email}."
               if support_email else "Need an adjustment (for example extra time or no camera)? Reply to the "
                                     "recruiter who contacted you.")
    text = (
        f"Hello {candidate_name},\n\n"
        f"{'This is a reminder that you are' if reminder else 'You are'} invited to the first-round interview for "
        f"the {role} role{at}.\n\n"
        f"What it is: a conversational interview with an AI interviewer, about {minutes} minutes long. It asks one "
        f"question at a time, follows up on your answers, and you reply by speaking (or typing). People on the "
        f"hiring team review every interview and make all decisions.\n\n"
        f"{when}Complete it by: {closes:%d %b %Y, %H:%M} UTC\n\n"
        f"You will need:\n" + "".join(f"- {r}\n" for r in reqs) + "\n"
        f"Privacy and recording: {privacy} Before anything starts you will see exactly what is collected and you "
        f"choose whether to continue.\n\n"
        f"Your personal link: {{link}}\n"
        f"This link is only for you. Do not forward it. {'Earlier links no longer work. ' if reminder else ''}"
        f"It stops working after you finish the interview or on the date above.\n\n{support}\n"
    )
    body = (
        f'<h1 style="margin:0 0 12px;font-size:21px;line-height:1.3;">{"Reminder: " if reminder else ""}'
        f'Your first-round interview for {_e(role)}{_e(at)}</h1>'
        f'<p style="margin:0 0 12px;">Hello {_e(candidate_name)},</p>'
        f'<p style="margin:0 0 12px;">You are invited to a conversational first-round interview with an AI '
        f'interviewer. It asks one question at a time, follows up on what you say, and you answer by speaking '
        f'(typing works too). <strong>People on the hiring team review every interview and make all decisions.</strong></p>'
        + _rows([("Role", f"{role}{at}"), ("Length", f"About {minutes} minutes"),
                 *([("Scheduled", f"{scheduled_for:%d %b %Y, %H:%M} UTC")] if scheduled_for else []),
                 ("Complete by", f"{closes:%d %b %Y, %H:%M} UTC")])
        + _button("Start your interview")
        + '<h2 style="margin:20px 0 6px;font-size:15px;">What you will need</h2><ul style="margin:0 0 8px;padding-left:20px;">'
        + "".join(f'<li style="margin:2px 0;">{_e(r)}</li>' for r in reqs) + "</ul>"
        + f'<h2 style="margin:20px 0 6px;font-size:15px;">Privacy and recording</h2><p style="margin:0 0 8px;">{_e(privacy)} '
          f'Before anything starts you will see exactly what is collected and choose whether to continue.</p>'
        + f'<p style="margin:16px 0 0;font-size:13px;color:{MUTED};">This link is personal. Please do not forward it. '
          f'{"Earlier links no longer work. " if reminder else ""}It stops working once you finish or after the date above.</p>'
    )
    html = _shell(f"Your interview for {role}{at}: complete by {closes:%d %b}", body, _e(support))
    return subject, text, html


def _bar(value: float, maximum: float, color: str = ACCENT) -> str:
    pct = 0 if maximum <= 0 else max(2, round(100 * value / maximum)) if value else 0
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
            f'<td style="background:#e2e8f0;border-radius:4px;height:10px;"><div style="width:{pct}%;height:10px;'
            f'background:{color};border-radius:4px;"></div></td></tr></table>')


def campaign_report(snapshot: dict) -> tuple[str, str, str]:
    """(subject, text, html). The snapshot holds aggregate numbers and candidate names only (no contact details)."""
    s = snapshot
    t = s["totals"]
    title = s["job_title"]
    subject = f"Interview campaign summary: {title}"
    pct = (lambda v: "n/a" if v is None else f"{round(v * 100)}%")
    mins = (lambda v: "n/a" if v is None else f"{v:.0f} min")
    kpis = [("Candidates imported", t["candidates"]), ("Invitations sent", t["invitations_sent"]),
            ("Email failures", t["invitations_failed"]), ("Interviews completed", t["completed"]),
            ("Pending (not started or in progress)", t["pending"]), ("Withdrawn", t["withdrawn"]),
            ("Expired invitations", t["expired"]), ("Completion rate", pct(s["rates"]["completion_rate"])),
            ("Average interview length", mins(s["average_duration_minutes"]))]
    lines = [f"Campaign summary: {title} (campaign {s['campaign_ref']})", f"Reason: {s['trigger_label']}", ""]
    lines += [f"{k}: {v}" for k, v in kpis]
    lines += ["", "Score distribution (overall score 1-5, AI-assessed, before recruiter review):"]
    lines += [f"  {b['label']}: {b['count']}" for b in s["score_distribution"]]
    lines += ["", "Strongest candidates by assessment score:"]
    lines += [f"  {c['name']}: {c['score']:.1f} ({c['recommendation']})" for c in s["top_candidates"]] or ["  none yet"]
    lines += ["", "Recommended for human review:"]
    lines += [f"  {c['name']}: {c['reason']}" for c in s["needs_human_review"]] or ["  none"]
    lines += ["", "Skill gaps across the applicant pool:"]
    lines += [f"  {g['label']}: {g['detail']}" for g in s["skill_gaps"]] or ["  not enough evaluated interviews yet"]
    lines += ["", "AI scores are a first-round aid. They are not hiring decisions.", "",
              "Full details (sign-in required): {link}"]
    text = "\n".join(str(x) for x in lines)

    maxb = max([b["count"] for b in s["score_distribution"]] + [1])
    kpi_html = "".join(
        f'<td width="33%" style="padding:10px;border:1px solid #e2e8f0;border-radius:8px;vertical-align:top;">'
        f'<div style="font-size:12px;color:{MUTED};">{_e(k)}</div><div style="font-size:20px;font-weight:600;">{_e(v)}</div></td>'
        + ('</tr><tr>' if i % 3 == 2 and i < len(kpis) - 1 else '')
        for i, (k, v) in enumerate(kpis))
    dist = "".join(
        f'<tr><td style="padding:3px 10px 3px 0;font-size:13px;white-space:nowrap;">{_e(b["label"])}</td>'
        f'<td width="100%">{_bar(b["count"], maxb)}</td><td style="padding-left:8px;font-size:13px;">{b["count"]}</td></tr>'
        for b in s["score_distribution"])

    def table(headers: list[str], rows: list[list]) -> str:
        if not rows:
            return f'<p style="color:{MUTED};font-size:13px;margin:4px 0;">None yet.</p>'
        th = "".join(f'<th align="left" style="padding:6px 8px;font-size:12px;color:{MUTED};border-bottom:1px solid #e2e8f0;">{_e(h)}</th>' for h in headers)
        trs = "".join("<tr>" + "".join(f'<td style="padding:6px 8px;font-size:13px;border-bottom:1px solid #f1f5f9;">{_e(c)}</td>' for c in r) + "</tr>" for r in rows)
        return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{th and "<tr>" + th + "</tr>"}{trs}</table>'

    body = (
        f'<h1 style="margin:0 0 4px;font-size:20px;">Campaign summary: {_e(title)}</h1>'
        f'<p style="margin:0 0 16px;color:{MUTED};font-size:13px;">Campaign {_e(s["campaign_ref"])} · {_e(s["trigger_label"])} · '
        f'generated {_e(s["generated_at"][:16].replace("T", " "))} UTC</p>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="6" style="border-collapse:separate;"><tr>{kpi_html}</tr></table>'
        f'<h2 style="margin:22px 0 6px;font-size:15px;">Score distribution</h2>'
        f'<p style="margin:0 0 6px;font-size:12px;color:{MUTED};">Overall AI-assessed score (1-5), {s["evaluated"]} evaluated interview(s).'
        f'{" Small sample: read with care." if s["evaluated"] < 5 else ""}</p>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{dist}</table>'
        f'<h2 style="margin:22px 0 6px;font-size:15px;">Strongest candidates by assessment score</h2>'
        + table(["Candidate", "Score", "AI recommendation", "Coverage"],
                [[c["name"], f'{c["score"]:.1f}', c["recommendation"], pct(c["coverage"])] for c in s["top_candidates"]])
        + '<h2 style="margin:22px 0 6px;font-size:15px;">Recommended for human review</h2>'
        + table(["Candidate", "Why"], [[c["name"], c["reason"]] for c in s["needs_human_review"]])
        + '<h2 style="margin:22px 0 6px;font-size:15px;">Skill gaps across the applicant pool</h2>'
        + table(["Area", "Finding"], [[g["label"], g["detail"]] for g in s["skill_gaps"]])
        + _button("Open the campaign dashboard")
        + f'<p style="font-size:12px;color:{MUTED};margin:0;">AI scores are a first-round aid, not hiring decisions. '
          f'Contact details are left out of this email on purpose; open the dashboard for full reports.</p>'
    )
    html = _shell(f"{t['completed']} of {t['invitations_sent']} interviews completed for {title}", body,
                  "You receive this because you run this campaign on Rec-sol.")
    return subject, text, html
