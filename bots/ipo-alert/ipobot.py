#!/usr/bin/env python3

import requests
import re
import logging

from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo


# ============================================================
# CONFIGURATION
# ============================================================

SCRIPT_ROOT = Path(__file__).resolve().parents[2]
CREDENTIALS_FILE = SCRIPT_ROOT / "config" / "credentials" / "telegram.env"

NSE_HOME = "https://www.nseindia.com"
NSE_IPO_URL = "https://www.nseindia.com/api/ipo-current-issue"

TIMEZONE = "Asia/Kolkata"


# ============================================================
# LOAD TELEGRAM CREDENTIALS
# ============================================================

def load_credentials():
    """
    Load BOT_TOKEN and CHAT_ID from telegram.env.
    """

    if not CREDENTIALS_FILE.exists():
        raise FileNotFoundError(
            f"Credentials file not found: {CREDENTIALS_FILE}"
        )

    credentials = {}

    with CREDENTIALS_FILE.open(
        "r",
        encoding="utf-8",
    ) as file:

        for line_number, line in enumerate(
            file,
            start=1,
        ):

            line = line.strip()

            # Ignore blank lines
            if not line:
                continue

            # Ignore comments
            if line.startswith("#"):
                continue

            # Ignore malformed lines
            if "=" not in line:
                print(
                    f"WARNING: Ignoring malformed line "
                    f"{line_number}"
                )
                continue

            key, value = line.split("=", 1)

            key = key.strip()
            value = value.strip()

            # Remove optional quotes
            if (
                len(value) >= 2
                and value[0] == value[-1]
                and value[0] in ('"', "'")
            ):
                value = value[1:-1]

            credentials[key] = value

    bot_token = credentials.get("BOT_TOKEN")
    chat_id = credentials.get("CHAT_ID")

    if not bot_token:
        raise ValueError(
            "BOT_TOKEN is missing from telegram.env"
        )

    if not chat_id:
        raise ValueError(
            "CHAT_ID is missing from telegram.env"
        )

    return bot_token, chat_id


TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID = (
    load_credentials()
)


# ============================================================
# NSE SESSION
# ============================================================

def get_nse_session():

    session = requests.Session()

    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/139.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "application/json, text/plain, */*"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.nseindia.com/",
        "Origin": "https://www.nseindia.com",
    })

    return session

# ============================================================
# FETCH IPO DATA
# ============================================================

def fetch_nse_ipos():

    session = get_nse_session()

    print("Fetching IPO information from NSE...")

    response = session.get(
        NSE_IPO_URL,
        timeout=20,
    )

    response.raise_for_status()

    data = response.json()

    print(
        f"NSE returned {len(data)} IPO record(s)."
    )

    return data

# ============================================================
# DATE PARSER
# ============================================================

def parse_nse_date(date_string):

    formats = [
	"%d-%b-%Y",
	"%d-%m-%Y",
	"%Y-%m-%d",
	"%d-%m-%y",
	"%d/%m/%Y",
	"%Y/%m/%d",
	"%a %b %d %Y",
        "%d %b %Y",
    ]

    for fmt in formats:

        try:
            return datetime.strptime(
                date_string.strip(),
                fmt,
            ).date()

        except ValueError:
            pass

    raise ValueError(
        f"Unknown NSE date format: {date_string}"
    )


# ============================================================
# FIND IPOs CLOSING TODAY
# ============================================================

def find_closing_today(ipos):

    today = datetime.now(
        ZoneInfo(TIMEZONE)
    ).date()

    print(
        f"Today's date: {today}"
    )

    closing_today = []

    for ipo in ipos:

        end_date = ipo.get("issueEndDate")

        if not end_date:
            continue

        try:

            closing_date = parse_nse_date(
                end_date
            )

        except ValueError:

            print(
                f"WARNING: Unable to parse date: "
                f"{end_date}"
            )

            continue

        if closing_date == today:
            closing_today.append(ipo)

    return closing_today


# ============================================================
# GMP
# ============================================================

from bs4 import BeautifulSoup


INVESTORGAIN_GMP_URL = (
    "https://www.investorgain.com/report/ipo-gmp-live/331/"
)


def fetch_gmp(symbol):

    result = {
        "price": None,
        "percentage": None,
        "previous_price": None,
        "difference": None,
        "difference_percentage": None,
        "low": None,
        "high": None,
    }

    try:

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 "
                "(KHTML, like Gecko) "
                "Chrome/139.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }

        response = requests.get(
            INVESTORGAIN_GMP_URL,
            headers=headers,
            timeout=20,
        )

        response.raise_for_status()

        soup = BeautifulSoup(
            response.text,
            "html.parser",
        )

        text = soup.get_text(
            " ",
            strip=True,
        )

        # ----------------------------------------------------
        # Find IPO row
        # ----------------------------------------------------

        symbol_upper = symbol.upper()

        if symbol_upper not in text:
            logger.warning(
                "IPO %s not found on InvestorGain GMP page",
                symbol,
            )
            return result

        # ----------------------------------------------------
        # Extract the Augmont-style GMP information
        #
        # Example:
        # Augmont Enterprises IPO CT
        # ₹325 (41.24%)
        # 190 ↓ / 395 ↑
        # ...
        # GMP: 310
        # 25-Aug
        # GMP: 325
        # ----------------------------------------------------

        pattern = re.compile(
            rf"{re.escape(symbol_upper)}.*?"
            r"₹([\d,]+)\s*\(([-\d.]+)%\).*?"
            r"([\d,]+)\s*↓\s*/\s*([\d,]+)\s*↑.*?"
            r"GMP:\s*([\d,]+).*?"
            r"GMP:\s*([\d,]+)",
            re.IGNORECASE | re.DOTALL,
        )

        match = pattern.search(text)

        if not match:

            logger.warning(
                "Unable to parse GMP for %s",
                symbol,
            )

            return result

        (
            current_price,
            percentage,
            low,
            high,
            previous_price,
            latest_price,
        ) = match.groups()

        current_price = int(
            current_price.replace(",", "")
        )

        percentage = float(
            percentage
        )

        low = int(
            low.replace(",", "")
        )

        high = int(
            high.replace(",", "")
        )

        previous_price = int(
            previous_price.replace(",", "")
        )

        latest_price = int(
            latest_price.replace(",", "")
        )

        # ----------------------------------------------------
        # Difference
        # ----------------------------------------------------

        difference = (
            latest_price - previous_price
        )

        if previous_price != 0:

            difference_percentage = (
                difference / previous_price
            ) * 100

        else:

            difference_percentage = None

        result.update(
            {
                "price": latest_price,
                "percentage": percentage,
                "previous_price": previous_price,
                "difference": difference,
                "difference_percentage": (
                    round(
                        difference_percentage,
                        2,
                    )
                    if difference_percentage is not None
                    else None
                ),
                "low": low,
                "high": high,
            }
        )

        logger.info(
            "GMP %s: ₹%s (%s%%), previous ₹%s, "
            "difference ₹%s",
            symbol,
            latest_price,
            percentage,
            previous_price,
            difference,
        )

        return result

    except Exception:

        logger.exception(
            "GMP fetch failed for %s",
            symbol,
        )

        return result

# ============================================================
# CREATE MESSAGE
# ============================================================

def create_message(ipo):

    symbol = ipo.get(
        "symbol",
        "N/A",
    )

    company = (
        ipo.get("companyName")
        or ipo.get("companyame")
        or symbol
    )

    offered = ipo.get(
        "noOfSharesOffered",
        "N/A",
    )

    bid = ipo.get(
        "noOfsharesBid",
        "N/A",
    )

    subscription = ipo.get(
        "noOfTime",
        "N/A",
    )

    issue_price = ipo.get(
        "issuePrice",
        "N/A",
    )

    # Format subscription nicely
    try:
        subscription_text = (
            f"{float(subscription):.2f}x"
        )
    except (ValueError, TypeError):
        subscription_text = str(subscription)

    # Format large share numbers
    try:
        offered_text = f"{float(offered):,.0f}"
    except (ValueError, TypeError):
        offered_text = str(offered)

    try:
        bid_text = f"{float(bid):,.0f}"
    except (ValueError, TypeError):
        bid_text = str(bid)

    gmp = fetch_gmp(symbol)

    gmp_price = gmp.get("price")
    gmp_percentage = gmp.get("percentage")
    gmp_difference = gmp.get("difference")
    gmp_difference_percentage = gmp.get(
        "difference_percentage"
    )
    gmp_low = gmp.get("low")
    gmp_high = gmp.get("high")

    if gmp_price is None:

    gmp_text = "N/A"

else:

    if gmp_difference is None:

        gmp_text = f"₹{gmp_price}"

    else:

        if gmp_difference > 0:

            arrow = "⬆️"
            sign = "+"

        elif gmp_difference < 0:

            arrow = "⬇️"
            sign = ""

        else:

            arrow = "➡️"
            sign = ""

        if gmp_difference_percentage is not None:

            gmp_text = (
                f"₹{gmp_price} "
                f"{arrow} "
                f"₹{abs(gmp_difference)} "
                f"({sign}{gmp_difference_percentage:.2f}%)"
            )

        else:

            gmp_text = (
                f"₹{gmp_price} "
                f"{arrow} "
                f"₹{abs(gmp_difference)}"
            )

    if gmp_percentage is not None:

        gmp_text += (
            f"\nGMP Gain: {gmp_percentage}%"
        )

    if gmp_low is not None and gmp_high is not None:

        gmp_text += (
            f"\n📊 GMP Range: "
            f"₹{gmp_low} ↓ / ₹{gmp_high} ↑"
        )
    else:

        gmp_text = f"₹{gmp_price}"

        if gmp_percentage is not None:
            gmp_text += (
                f" ({gmp_percentage}%)"
            )

    return (
        "🚨 <b>IPO Closing Today</b>\n\n"
        f"<b>{company}</b>\n"
        f"Symbol: <code>{symbol}</code>\n"
        f"Issue Price: ₹{issue_price}\n"
        f"GMP: {gmp_text}\n\n"
        f"<b>Subscription:</b> {subscription_text}\n"
        f"Shares Offered: {offered_text}\n"
        f"Shares Bid: {bid_text}\n\n"
        "⏰ IPO closes today."
    )

# ============================================================
# SEND TELEGRAM
# ============================================================

def send_telegram(message):

    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    )

    response = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML",
        },
        timeout=15,
    )

    if not response.ok:
        print(
            "Telegram API response:",
            response.text
        )

    response.raise_for_status()

# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 60)
    print("IPO Alert Bot")
    print("=" * 60)

    try:

        ipos = fetch_nse_ipos()

        closing_today = find_closing_today(
            ipos
        )

        if not closing_today:

            print(
                "No IPOs closing today."
            )

            return

        print(
            f"Found {len(closing_today)} "
            f"IPO(s) closing today."
        )

        for ipo in closing_today:

            message = create_message(ipo)

            print()
            print(message)
            print("-" * 60)

            send_telegram(message)

            print(
                "Telegram notification sent."
            )

    except Exception as exc:

        print(
            f"ERROR: {type(exc).__name__}: {exc}"
        )

        raise


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()
