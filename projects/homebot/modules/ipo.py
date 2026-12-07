import logging
import os
import requests

from datetime import datetime, time
from zoneinfo import ZoneInfo
from telegram.ext import CommandHandler
from modules.config import CHAT_ID

logger = logging.getLogger(__name__)

TIMEZONE = ZoneInfo("Asia/Kolkata")

NSE_IPO_URL = (
    "https://www.nseindia.com/api/ipo-current-issue"
)


# ============================================================
# NSE
# ============================================================

def fetch_nse_ipos():

    headers = {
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
    }

    response = requests.get(
        NSE_IPO_URL,
        headers=headers,
        timeout=20,
    )

    response.raise_for_status()

    data = response.json()

    logger.info(
        "NSE returned %d IPO record(s)",
        len(data),
    )

    return data


# ============================================================
# DATE
# ============================================================

def parse_nse_date(date_string):

    formats = [
        "%d-%b-%Y",
        "%d-%m-%Y",
        "%Y-%m-%d",
        "%d-%m-%y",
        "%d/%m/%Y",
        "%Y/%m/%d",
    ]

    for fmt in formats:

        try:
            return datetime.strptime(
                date_string.strip(),
                fmt,
            ).date()

        except ValueError:
            continue

    raise ValueError(
        f"Unknown NSE date format: {date_string}"
    )


# ============================================================
# FIND IPOs CLOSING TODAY
# ============================================================

def find_closing_today(ipos):

    today = datetime.now(TIMEZONE).date()

    closing_today = []

    for ipo in ipos:

        end_date = ipo.get("issueEndDate")

        if not end_date:
            continue

        try:
            closing_date = parse_nse_date(end_date)

        except ValueError:
            logger.warning(
                "Unable to parse IPO end date: %s",
                end_date,
            )
            continue

        if closing_date == today:
            closing_today.append(ipo)

    return closing_today


# ============================================================
# FORMATTING
# ============================================================

def format_number(value):

    try:
        return f"{float(value):,.0f}"

    except (ValueError, TypeError):
        return str(value)


def format_subscription(value):

    try:
        return f"{float(value):.2f}x"

    except (ValueError, TypeError):
        return str(value)


def format_issue_price(value):

    if not value:
        return "N/A"

    value = str(value).strip()

    # NSE normally returns:
    # Rs.285 to Rs.300
    # Rs.938 to Rs.988

    value = value.replace("Rs.", "")
    value = value.replace("Rs", "")
    value = value.strip()

    if " to " in value:
        low, high = value.split(
            " to ",
            1,
        )

        return f"₹{low.strip()}–₹{high.strip()}"

    return f"₹{value}"


# ============================================================
# GMP
# ============================================================

def fetch_gmp(symbol):

    api_key = os.environ.get("IPO_GURU_API_KEY")

    # API key not configured yet
    if not api_key:
        logger.info(
            "IPO Guru API key not configured; GMP unavailable for %s",
            symbol,
        )

        return {
            "price": None,
            "percentage": None,
            "updated_at": None,
        }

    headers = {
        "X-API-KEY": api_key,
        "Accept": "application/json",
    }

    try:

        response = requests.get(
            "https://www.ipoguru.in/api/v1/ipos",
            headers=headers,
            timeout=15,
        )

        response.raise_for_status()

        data = response.json()

        # API may return either:
        # {"data": [...]}
        # or directly [...]
        ipos = (
            data.get("data", [])
            if isinstance(data, dict)
            else data
        )

        symbol_upper = symbol.upper().strip()

        for ipo in ipos:

            api_symbol = str(
                ipo.get("symbol", "")
            ).upper().strip()

            if api_symbol != symbol_upper:
                continue

            gmp = ipo.get("gmp") or {}

            logger.info(
                "GMP found for %s: price=%s percentage=%s",
                symbol,
                gmp.get("price"),
                gmp.get("percentage"),
            )

            return {
                "price": gmp.get("price"),
                "percentage": gmp.get("percentage"),
                "updated_at": gmp.get("updated_at"),
            }

        logger.warning(
            "GMP not found for symbol %s",
            symbol,
        )

    except requests.RequestException as e:

        logger.error(
            "GMP API error for %s: %s",
            symbol,
            e,
        )

    except (ValueError, TypeError) as e:

        logger.error(
            "GMP parsing error for %s: %s",
            symbol,
            e,
        )

    return {
        "price": None,
        "percentage": None,
        "updated_at": None,
    }

# ============================================================
# MESSAGE
# ============================================================

def create_message(ipo):

    symbol = ipo.get(
        "symbol",
        "N/A",
    )

    company = ipo.get(
        "companyName",
        symbol,
    )

    issue_price = format_issue_price(
        ipo.get("issuePrice")
    )

    subscription = format_subscription(
        ipo.get("noOfTime")
    )

    offered = format_number(
        ipo.get("noOfSharesOffered")
    )

    # NSE field is actually noOfsharesBid
    bid = format_number(
        ipo.get("noOfsharesBid")
    )

    gmp = fetch_gmp(symbol)

    gmp_price = gmp.get("price")
    gmp_percentage = gmp.get("percentage")

    if gmp_price is None:

        gmp_text = "N/A"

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
        f"Issue Price: {issue_price}\n"
        f"GMP: {gmp_text}\n\n"
        f"<b>Subscription:</b> {subscription}\n"
        f"Shares Offered: {offered}\n"
        f"Shares Bid: {bid}\n\n"
        "⏰ IPO closes today."
    )


# ============================================================
# DAILY JOB
# ============================================================

# ============================================================
# IPO CHECK
# ============================================================

async def run_ipo_check(send_message):

    logger.info("Running IPO check...")

    try:

        ipos = fetch_nse_ipos()

        closing_today = find_closing_today(ipos)

        if not closing_today:

            logger.info("No IPOs closing today.")
            await send_message(
                "ℹ️ No IPOs closing today."
            )
            return

        logger.info(
            "%d IPO(s) closing today.",
            len(closing_today),
        )

        for ipo in closing_today:

            message = create_message(ipo)

            await send_message(
                message,
                parse_mode="HTML",
            )

            logger.info(
                "IPO notification sent for %s",
                ipo.get("symbol", "N/A"),
            )

    except Exception:

        logger.exception("IPO check failed")

        await send_message(
            "❌ IPO check failed. Check HomeBot logs."
        )


# ============================================================
# DAILY JOB
# ============================================================

async def ipo_daily_job(context):

    async def send_message(text, parse_mode=None):

        await context.bot.send_message(
            chat_id=CHAT_ID,
            text=text,
            parse_mode=parse_mode,
        )

    await run_ipo_check(send_message)


# ============================================================
# MANUAL TELEGRAM COMMAND
# ============================================================

async def ipo_command(update, context):

    logger.info(
        "Manual IPO check requested by chat %s",
        update.effective_chat.id,
    )

    async def send_message(text, parse_mode=None):

        await update.message.reply_text(
            text,
            parse_mode=parse_mode,
        )

    await run_ipo_check(send_message)


# ============================================================
# REGISTER WITH HOMEBOT
# ============================================================

def register(app):

    # Automatic daily IPO alert
    app.job_queue.run_daily(
        ipo_daily_job,
        time=time(
            hour=14,
            minute=5,
            tzinfo=TIMEZONE,
        ),
        name="ipo-daily-check",
    )

    # Manual IPO check
    app.add_handler(
        CommandHandler("ipo", ipo_command)
    )

    logger.info(
        "IPO scheduler registered for 14:05 IST"
    )

    logger.info(
        "IPO /ipo command registered"
    )

