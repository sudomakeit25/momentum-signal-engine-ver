# Every Alpaca request gets a time limit (src/data/alpaca_timeouts.py). Done
# here so it is in place before any module in this package builds a client.
from src.data.alpaca_timeouts import install as _install_alpaca_timeouts

_install_alpaca_timeouts()
