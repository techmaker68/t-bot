"""
bot.py — command-line runner. Drives the shared TradingEngine.

Run:  python bot.py
Stop: Ctrl-C, or create a file named STOP in this folder.

(For the web UI with live logs + a kill-switch button, run dashboard.py instead.)
"""

import signal
from engine import TradingEngine


def main():
    engine = TradingEngine()  # logs to console by default

    # Ctrl-C sets the stop event so the loop exits cleanly.
    def handle_sigint(sig, frame):
        engine.log("Ctrl-C received. Stopping...")
        engine.stop_event.set()
    signal.signal(signal.SIGINT, handle_sigint)

    engine.run()


if __name__ == "__main__":
    main()
