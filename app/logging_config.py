import logging
from logging.handlers import RotatingFileHandler
from contextvars import ContextVar
import os

client_ip_ctx: ContextVar[str] = ContextVar("client_ip", default="-")
request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

class RequsetContextFilter(logging.Filter):
    def filter(self, record):
        record.client_ip = client_ip_ctx.get()
        record.request_id = request_id_ctx.get()
        return True

def setup_logging():
    os.makedirs("logs", exist_ok=True)

    log_format = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | ip=%(client_ip)s | req=%(request_id)s | %(name)s | %(message)s",
        datefmt="%d-%m-%Y %H:%M:%S"
    )

    context_filter = RequsetContextFilter()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(log_format)
    console_handler.addFilter(context_filter)

    app_file_handler = RotatingFileHandler(
        "logs/app.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    app_file_handler.setLevel(logging.INFO)
    app_file_handler.setFormatter(log_format)
    app_file_handler.addFilter(context_filter)

    error_file_handler = RotatingFileHandler(
        "logs/errors.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    error_file_handler.setLevel(logging.ERROR)
    error_file_handler.setFormatter(log_format)
    error_file_handler.addFilter(context_filter)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    if not root_logger.handlers:
        root_logger.addHandler(console_handler)
        root_logger.addHandler(app_file_handler)
        root_logger.addHandler(error_file_handler)