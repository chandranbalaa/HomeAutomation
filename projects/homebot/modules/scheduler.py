import logging

logger = logging.getLogger(__name__)

_app = None
_shutdown_job = None


def start_scheduler(app):
    global _app
    _app = app
    logger.info("Scheduler started")


def schedule_shutdown(minutes, callback):

    global _shutdown_job

    cancel_shutdown()

    async def shutdown_job(context):
        await callback()

    _shutdown_job = _app.job_queue.run_once(
        shutdown_job,
        when=minutes * 60,
        name="firestick-shutdown",
    )


def cancel_shutdown():

    global _shutdown_job

    if _shutdown_job:
        _shutdown_job.schedule_removal()
        _shutdown_job = None


def shutdown_pending():

    return _shutdown_job is not None
