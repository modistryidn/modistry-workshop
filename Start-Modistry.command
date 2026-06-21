#!/bin/bash
# Double-click this file to start the ModistryIDN Workshop System.
# (macOS may ask the first time: right-click → Open → Open.)
cd "$(dirname "$0")"
echo "Starting ModistryIDN Workshop System..."
echo "Keep this window OPEN while staff are using the app."
echo "Close this window (or press Ctrl+C) to stop."
echo ""
python3 server.py
