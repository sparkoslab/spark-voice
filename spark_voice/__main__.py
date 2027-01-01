"""python3 -m spark_voice            open http://localhost:8336
python3 -m spark_voice --demo     try it with nothing installed
python3 -m spark_voice --lan      also from your phone and your orb at home, with a key"""
import argparse
import os
import sys
from pathlib import Path


def get_whisper(name):
    try:
        from faster_whisper import download_model
    except ImportError:
        raise SystemExit("This needs one free package. Install it with:  python3 -m pip install faster-whisper") from None
    print("Fetching %s from huggingface.co. This happens once; after that Whisper works without the internet." % name, flush=True)
    try:
        download_model(name)
    except Exception as e:
        raise SystemExit("That didn't work: %s" % " ".join(str(e).split())[:300]) from None
    print("Done.")


def main(argv=None):
    if sys.version_info < (3, 9):
        raise SystemExit("Spark Voice needs Python 3.9 or newer")
    from . import config, web
    from .app import Hub, build
    p = argparse.ArgumentParser(prog="python3 -m spark_voice", description="Talk to your own computer. Your voice never leaves your home.")
    p.add_argument("--demo", action="store_true", help="try it with nothing installed: sample phrases, a made-up home and a humming voice")
    p.add_argument("--port", type=int, default=8336)
    p.add_argument("--lan", action="store_true", help="let your phone and your orb at home connect (with a key)")
    p.add_argument("--host-name", action="append", default=[], help="an extra name this server answers to, e.g. box.local")
    p.add_argument("--cert", help="your own certificate file for --lan, instead of a home-made one")
    p.add_argument("--cert-key", help="its key, when that is a separate file")
    p.add_argument("--get-whisper", metavar="MODEL", help="fetch a Whisper model once, e.g. base.en, then stop")
    p.add_argument("--folder", default=os.environ.get("SPARK_OS_FOLDER") or "~/.spark-os", help="where voice.yaml lives (default ~/.spark-os)")
    args = p.parse_args(argv)
    if args.get_whisper:
        return get_whisper(args.get_whisper)
    folder = Path(args.folder).expanduser()
    try:
        hub = Hub(folder, args.demo)
    except config.ConfigError as e:
        raise SystemExit("There is a mistake in voice.yaml. %s" % e) from None
    srv = web.start(build(hub), args.port, args.lan, folder, config.lan_key(folder) if args.lan else None, args.host_name, args.cert, args.cert_key, args.demo)
    if args.demo:
        print("This is the demo: it knows a few sample phrases and hums its answers. Connect real engines on the Setup page.", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
