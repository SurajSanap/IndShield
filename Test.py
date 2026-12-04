"""Compatibility entry point for initializing the local database."""

from app import app

if __name__ == "__main__":
    app.cli.main(args=["init-db"])
