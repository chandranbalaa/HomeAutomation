import subprocess
import logging

logger = logging.getLogger(__name__)


def run(command: str, timeout: int = 10):
    """
    Run an adb command.

    Example:
        run("shell input keyevent 3")
    """

    cmd = f"adb {command}"

    try:
        result = subprocess.run(
            cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

        return {
            "success": result.returncode == 0,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
            "code": result.returncode,
        }

    except Exception as e:
        logger.exception(e)
        return {
            "success": False,
            "stdout": "",
            "stderr": str(e),
            "code": -1,
        }


def shell(command: str):
    return run(f"shell {command}")


def connect(ip: str):
    return run(f"connect {ip}")


def disconnect():
    return run("disconnect")
