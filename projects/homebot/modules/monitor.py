import logging

import modules.firestick_controller as firestick

logger = logging.getLogger(__name__)

_last_package = None


async def monitor_job(context):

    global _last_package

    try:
        package = firestick.current_package()

        if package and package != _last_package:
            logger.info("App changed: %s", package)
            print(f"App changed: {package}")

            _last_package = package

    except Exception:
        logger.exception("Firestick monitor failed")


def start_monitor(app):

    if app.job_queue is None:
        raise RuntimeError(
            "JobQueue is not available. Install: "
            "pip install 'python-telegram-bot[job-queue]'"
        )

    app.job_queue.run_repeating(
        monitor_job,
        interval=20,
        first=5,
        name="firestick-monitor",
    )

    logger.info("Firestick monitor started")
