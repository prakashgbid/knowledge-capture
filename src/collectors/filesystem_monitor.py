#!/usr/bin/env python3
"""
File System Monitor for PKA
Watches work directories for relevant files and indexes content
"""

import os
import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Set
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileSystemEvent

from collectors.base_collector import BaseDataCollector, CollectedItem


class FileEventHandler(FileSystemEventHandler):
    """Handle file system events and queue them"""

    def __init__(self, collector):
        super().__init__()
        self.collector = collector

    def on_created(self, event: FileSystemEvent):
        if not event.is_directory and self.collector._should_process(event.src_path):
            asyncio.create_task(self.collector._process_file(event.src_path, "created"))

    def on_modified(self, event: FileSystemEvent):
        if not event.is_directory and self.collector._should_process(event.src_path):
            asyncio.create_task(self.collector._process_file(event.src_path, "modified"))


class FileSystemMonitor(BaseDataCollector):
    """
    Monitor file system for work-related files.

    Watches:
    - Documents directory
    - Code directories
    - Desktop (for quick notes)
    - OneDrive (work files)

    File Types:
    - Text files (.txt, .md)
    - Documents (.pdf, .docx) - metadata only
    - Code files (.py, .js, .ts, .java, etc.)
    - Configuration (.yaml, .json, .xml)

    Ignores:
    - node_modules, .git, build folders
    - Binary files (images, videos, etc.)
    - Temporary files
    """

    # File extensions to monitor
    TEXT_EXTENSIONS = {'.txt', '.md', '.markdown', '.rst'}
    CODE_EXTENSIONS = {'.py', '.js', '.ts', '.jsx', '.tsx', '.java', '.go', '.rs', '.cpp', '.c', '.h'}
    CONFIG_EXTENSIONS = {'.yaml', '.yml', '.json', '.xml', '.toml', '.ini', '.conf'}
    DOC_EXTENSIONS = {'.pdf', '.docx', '.doc', '.pptx', '.xlsx'}

    # Directories to ignore
    IGNORE_DIRS = {
        'node_modules', '.git', '.svn', 'build', 'dist', 'target',
        '__pycache__', '.pytest_cache', '.mypy_cache', '.tox',
        'venv', '.venv', 'env', '.env',
        'Library', 'Applications', '.Trash'
    }

    def __init__(
        self,
        watch_dirs: List[str] = None,
        max_file_size_mb: int = 10,
        poll_interval: float = 5.0
    ):
        super().__init__(
            name="filesystem",
            poll_interval=poll_interval
        )

        # Default watch directories — LOCAL only (never OneDrive / CloudStorage).
        home = str(Path.home())
        self.watch_dirs = watch_dirs or [
            f"{home}/Desktop",
            f"{home}/code",
            f"{home}/pka/data",
        ]

        self.max_file_size_mb = max_file_size_mb
        self.observer: Optional[Observer] = None
        self._processing_queue: asyncio.Queue = asyncio.Queue()

    async def connect(self) -> bool:
        """Initialize file system monitoring"""
        try:
            print(f"[{self.name}] Initializing file system monitoring...")

            # Validate watch directories
            valid_dirs = []
            for watch_dir in self.watch_dirs:
                if os.path.exists(watch_dir):
                    valid_dirs.append(watch_dir)
                    print(f"[{self.name}] Watching: {watch_dir}")
                else:
                    print(f"[{self.name}] Skipping (not found): {watch_dir}")

            if not valid_dirs:
                print(f"[{self.name}] No valid directories to watch")
                return False

            self.watch_dirs = valid_dirs

            # Create watchdog observer
            self.observer = Observer()
            event_handler = FileEventHandler(self)

            for watch_dir in self.watch_dirs:
                self.observer.schedule(event_handler, watch_dir, recursive=True)

            self.observer.start()
            print(f"[{self.name}] File system monitoring started")

            return True

        except Exception as e:
            print(f"[{self.name}] Connection error: {e}")
            return False

    async def disconnect(self):
        """Stop file system monitoring"""
        try:
            if self.observer:
                self.observer.stop()
                self.observer.join(timeout=5)
        except Exception as e:
            print(f"[{self.name}] Disconnect error: {e}")

    async def collect(self) -> List[CollectedItem]:
        """
        Collect processed files from queue.
        (File events are processed by watchdog and added to queue)
        """
        items = []

        # Process any queued items
        while not self._processing_queue.empty():
            try:
                item = self._processing_queue.get_nowait()
                items.append(item)
            except asyncio.QueueEmpty:
                break

        return items

    def _should_process(self, file_path: str) -> bool:
        """Check if file should be processed"""
        path = Path(file_path)

        # Check if in ignored directory
        for part in path.parts:
            if part in self.IGNORE_DIRS:
                return False

        # Check file extension
        ext = path.suffix.lower()
        allowed_extensions = (
            self.TEXT_EXTENSIONS |
            self.CODE_EXTENSIONS |
            self.CONFIG_EXTENSIONS |
            self.DOC_EXTENSIONS
        )

        if ext not in allowed_extensions:
            return False

        # Check file size
        try:
            size_mb = path.stat().st_size / (1024 * 1024)
            if size_mb > self.max_file_size_mb:
                return False
        except:
            return False

        return True

    async def _process_file(self, file_path: str, event_type: str):
        """Process a file and add to queue"""
        try:
            path = Path(file_path)

            # Get file metadata
            stat = path.stat()
            modified_time = datetime.fromtimestamp(stat.st_mtime)
            size_bytes = stat.st_size

            # Read content (for text/code files only)
            content = None
            ext = path.suffix.lower()

            if ext in (self.TEXT_EXTENSIONS | self.CODE_EXTENSIONS | self.CONFIG_EXTENSIONS):
                try:
                    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                except Exception as e:
                    print(f"[{self.name}] Error reading {file_path}: {e}")
                    content = None

            # For documents, just store metadata
            file_data = {
                "file_path": str(path),
                "file_name": path.name,
                "file_type": ext,
                "size_bytes": size_bytes,
                "modified_time": modified_time.isoformat(),
                "event_type": event_type,
                "content": content,
                "content_preview": content[:500] if content else None
            }

            # Generate hash for deduplication
            hash_input = f"{file_path}:{modified_time.isoformat()}:{size_bytes}"
            content_hash = hashlib.sha256(hash_input.encode()).hexdigest()

            # Create collected item
            item = CollectedItem(
                source="filesystem",
                source_id=str(path),
                content_hash=content_hash,
                timestamp=modified_time,
                data=file_data
            )

            # Add to queue
            await self._processing_queue.put(item)

            print(f"[{self.name}] {event_type.upper()}: {path.name}")

        except Exception as e:
            print(f"[{self.name}] Error processing {file_path}: {e}")

    async def scan_existing_files(self, days_back: int = 7) -> List[CollectedItem]:
        """
        Scan for existing files modified in the last N days.
        Useful for initial indexing.
        """
        items = []
        cutoff_time = datetime.now().timestamp() - (days_back * 24 * 60 * 60)

        for watch_dir in self.watch_dirs:
            for root, dirs, files in os.walk(watch_dir):
                # Skip ignored directories
                dirs[:] = [d for d in dirs if d not in self.IGNORE_DIRS]

                for file_name in files:
                    file_path = os.path.join(root, file_name)

                    if not self._should_process(file_path):
                        continue

                    try:
                        stat = os.stat(file_path)
                        if stat.st_mtime < cutoff_time:
                            continue

                        # Process this file
                        await self._process_file(file_path, "scanned")

                        # Get from queue
                        if not self._processing_queue.empty():
                            item = await self._processing_queue.get()
                            items.append(item)

                    except Exception as e:
                        continue

        print(f"[{self.name}] Scanned {len(items)} files from last {days_back} days")
        return items


# Example usage
async def main():
    monitor = FileSystemMonitor()

    def on_file(item: CollectedItem):
        file_data = item.data
        print(f"[{file_data['event_type']}] {file_data['file_name']} ({file_data['size_bytes']} bytes)")

    monitor.on_item_collected(on_file)

    # Start monitoring
    if await monitor.connect():
        monitor.start()

        print("\n=== Scanning existing files ===")
        existing = await monitor.scan_existing_files(days_back=7)
        print(f"Found {len(existing)} recent files")

        # Monitor for 60 seconds
        print("\n=== Monitoring for changes (60s) ===")
        await asyncio.sleep(60)

        await monitor.stop()

        print("\n=== STATS ===")
        import json
        print(json.dumps(monitor.get_status(), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
