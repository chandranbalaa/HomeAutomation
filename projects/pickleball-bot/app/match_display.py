import html


def format_court_match(match, tournament_format=None, html_mode=True,
                       include_round=False, compact=False):
    status = str(match.get("status") or "scheduled").lower()

    status_icons = {
        "scheduled": "⏳",
        "pending": "⏳",
        "completed": "✅",
        "forfeited": "🏳️",
        "abandoned": "🏁",
    }
    icon = status_icons.get(status, "ℹ️")

    def safe(value):
        value = str(value or "").strip()
        return html.escape(value) if html_mode else value

    def player(key):
        return safe(match.get(key))

    raw_number = match.get("match_number")
    try:
        number = f"{int(raw_number):02d}"
    except (TypeError, ValueError):
        number = safe(raw_number or "?")

    marker = "📍" if number == "01" else "🏓"
    header = f"{marker} <b>MATCH {number}</b> · {icon}" if html_mode else (
        f"{marker} MATCH {number} · {icon}"
    )

    details = []
    if include_round and match.get("round_number") is not None:
        details.append(f"Round {safe(match['round_number'])}")
    if match.get("is_revenge"):
        details.append("🔁 REVENGE")
    if details:
        header += " · " + " · ".join(details)

    fmt = match.get("format") or tournament_format or "fixed_doubles"

    team_a = [player("team_a1")]
    team_b = [player("team_b1")]

    if fmt != "singles":
        team_a.append(player("team_a2"))
        team_b.append(player("team_b2"))

    team_a_text = " • ".join(name for name in team_a if name)
    team_b_text = " • ".join(name for name in team_b if name)

    output = [
        header,
        f"🔵 {team_a_text}",
        "          ⚡",
        f"🔴 {team_b_text}",
    ]

    if status == "completed":
        score_a = match.get("score_a")
        score_b = match.get("score_b")
        if score_a is not None and score_b is not None:
            score = safe(f"{score_a} – {score_b}")
            output.append(
                f"📊 Score: <b>{score}</b>" if html_mode
                else f"📊 Score: {score}"
            )

    elif status == "forfeited":
        side = safe(match.get("forfeiting_side") or "?")
        output.append(f"🚫 Side {side} forfeited")
        reason = match.get("forfeit_reason")
        if reason:
            output.append(f"Reason: {safe(reason)}")

    elif status == "abandoned":
        reason = match.get("abandonment_reason")
        if reason:
            output.append(f"Reason: {safe(reason)}")

    return "\n".join(output)
