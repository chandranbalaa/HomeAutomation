import subprocess
from pathlib import Path

from telegram import Update
from telegram.ext import CommandHandler, ContextTypes


async def wakenuc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        result = subprocess.run(
            [str(Path(__file__).resolve().parents[3] / "network/wake-nuc.sh")],
            capture_output=True,
            text=True,
            timeout=10,
        )

        output = (result.stdout + result.stderr).strip()

        if result.returncode == 0:
            if not output:
                output = "✅ Wake command completed."
            await update.message.reply_text(output)
        else:
            await update.message.reply_text(
                f"❌ Command failed\n\n{output}"
            )

    except subprocess.TimeoutExpired:
        await update.message.reply_text("❌ Wake command timed out.")

    except Exception as e:
        await update.message.reply_text(f"❌ {e}")


def register(app):
    app.add_handler(CommandHandler("wakenuc", wakenuc))
