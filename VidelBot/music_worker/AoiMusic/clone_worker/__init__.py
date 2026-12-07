"""Videl's per-clone Music worker implementation.

Unlike the archived single-bot application beside this package, these modules
create no global Telegram clients. The worker engine owns one isolated bot
client (and optional assistant/player) per active clone.
"""
