"""Run the lettuce dashboard on this PC.

    python dashboard.py                # http://127.0.0.1:5000
    python dashboard.py --host 0.0.0.0 # reachable from other devices on the network
"""
import argparse

from app import create_app

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    # DEBUG is passed in up front so create_app knows to wait for the reloader's child process.
    create_app({"DEBUG": args.debug}).run(host=args.host, port=args.port, debug=args.debug, threaded=True)
