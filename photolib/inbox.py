"""Bring in what was copied into Photos/Inbox/: Image Capture, USB or Finder copies.

  ./run.command photolib.inbox

Ingests new files there, renders thumbnails, pairs Live Photos and regroups, so they show up in Organised.
Prints how many were new and how many were already in the library. Files are never moved or changed.
"""
from .upload import main

if __name__ == "__main__":
    main()
