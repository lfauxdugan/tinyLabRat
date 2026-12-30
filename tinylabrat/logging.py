"""Discard vendor diagnostics that may include Slack payloads or tokens."""

import logging

vendor_logger = logging.Logger("tinylabrat.vendor", level=logging.CRITICAL)
vendor_logger.addHandler(logging.NullHandler())
vendor_logger.propagate = False
