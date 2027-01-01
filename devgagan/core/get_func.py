# ---------------------------------------------------
# File Name: get_func.py
# Description: A Pyrogram bot for downloading files from Telegram channels or groups 
#              and uploading them back to Telegram.
# Author: Gagan
# GitHub: https://github.com/devgaganin/
# Telegram: https://t.me/team_spy_pro
# YouTube: https://youtube.com/@dev_gagan
# Created: 2025-01-11
# Last Modified: 2025-01-11
# Version: 2.0.5
# License: MIT License
# ---------------------------------------------------

import asyncio
import shutil
import logging
import os
import re
import time
import gc
from typing import Dict, Set, Optional, Union, Any, Tuple, List
from pathlib import Path
from functools import lru_cache, wraps
from collections import defaultdict
from dataclasses import dataclass, field
from contextlib import asynccontextmanager, suppress
import aiofiles
import pymongo
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message
from pyrogram.errors import FloodWait, PeerIdInvalid, ChannelBanned, ChannelInvalid, ChannelPrivate, ChatIdInvalid, ChatInvalid, RPCError
from pyrogram.enums import ParseMode
from telethon.tl.types import DocumentAttributeVideo, DocumentAttributeFilename
from telethon import events, Button
from devgagan import app, sex as gf
from devgagan.core.func import *
from devgagan.core import td_download as td, td_upload
from devgagan.core.mongo import db as odb
from devgagantools import fast_upload
from config import MONGO_DB as MONGODB_CONNECTION_STRING, LOG_GROUP, OWNER_ID, STRING, API_ID, API_HASH

# Import pro userbot if STRING is available
if STRING:
    from devgagan import pro
else:
    pro = None

# Constants and Configuration
DEFAULT_UPLOAD_METHOD = "TDLib"

@dataclass
class BotConfig:
    DB_NAME: str = "smart_users"
    COLLECTION_NAME: str = "super_user"
    VIDEO_EXTS: Set[str] = field(default_factory=lambda: {
        'mp4', 'mov', 'avi', 'mkv', 'flv', 'wmv', 'webm', 'mpg', 'mpeg', 
        '3gp', 'ts', 'm4v', 'f4v', 'vob'
    })
    DOC_EXTS: Set[str] = field(default_factory=lambda: {
        'pdf', 'docx', 'txt', 'epub', 'docs'
    })
    IMG_EXTS: Set[str] = field(default_factory=lambda: {
        'jpg', 'jpeg', 'png', 'webp'
    })
    AUDIO_EXTS: Set[str] = field(default_factory=lambda: {
        'mp3', 'wav', 'flac', 'aac', 'm4a', 'ogg'
    })
    SIZE_LIMIT: int = 2 * 1024**3  # 2GB
    PART_SIZE: int = int(1.9 * 1024**3)  # 1.9GB for splitting
    SETTINGS_PIC: str = "settings.jpg"

@dataclass
class UserProgress:
    previous_done: int = 0
    previous_time: float = field(default_factory=time.time)

class DatabaseManager:
    """Enhanced database operations with error handling and caching"""
    def __init__(self, connection_string: str, db_name: str, collection_name: str):
        self.client = pymongo.MongoClient(connection_string)
        self.collection = self.client[db_name][collection_name]
        self._cache = {}
    
    def get_user_data(self, user_id: int, key: str, default=None) -> Any:
        cache_key = f"{user_id}:{key}"
        if cache_key in self._cache:
            return self._cache[cache_key]
        
        try:
            doc = self.collection.find_one({"_id": user_id})
            value = doc.get(key, default) if doc else default
            self._cache[cache_key] = value
            return value
        except Exception as e:
            print(f"Database read error: {e}")
            return default
    
    def save_user_data(self, user_id: int, key: str, value: Any) -> bool:
        cache_key = f"{user_id}:{key}"
        try:
            self.collection.update_one(
                {"_id": user_id}, 
                {"$set": {key: value}}, 
                upsert=True
            )
            self._cache[cache_key] = value
            return True
        except Exception as e:
            print(f"Database save error for {key}: {e}")
            return False
    
    def clear_user_cache(self, user_id: int):
        """Clear cache for specific user"""
        keys_to_remove = [key for key in self._cache.keys() if key.startswith(f"{user_id}:")]
        for key in keys_to_remove:
            del self._cache[key]
    
    def get_protected_channels(self) -> Set[int]:
        try:
            return {doc["channel_id"] for doc in self.collection.find({"channel_id": {"$exists": True}})}
        except:
            return set()
    
    def lock_channel(self, channel_id: int) -> bool:
        try:
            self.collection.insert_one({"channel_id": channel_id})
            return True
        except:
            return False
    
    def reset_user_data(self, user_id: int) -> bool:
        try:
            self.collection.update_one(
                {"_id": user_id}, 
                {"$unset": {
                    "delete_words": "", "replacement_words": "", 
                    "watermark_text": "", "duration_limit": "",
                    "custom_caption": "", "rename_tag": "",
                    "forward_text": ""
                }}
            )
            self.clear_user_cache(user_id)
            return True
        except Exception as e:
            print(f"Reset error: {e}")
            return False

class MediaProcessor:
    """Advanced media processing and file type detection"""
    def __init__(self, config: BotConfig):
        self.config = config
    
    def get_file_type(self, filename: str) -> str:
        """Determine file type based on extension"""
        ext = Path(filename).suffix.lower().lstrip('.')
        if ext in self.config.VIDEO_EXTS:
            return 'video'
        elif ext in self.config.IMG_EXTS:
            return 'photo'
        elif ext in self.config.AUDIO_EXTS:
            return 'audio'
        elif ext in self.config.DOC_EXTS:
            return 'document'
        return 'document'
    
class ProgressManager:
    """Enhanced progress tracking with better formatting"""
    def __init__(self):
        self.user_progress: Dict[int, UserProgress] = defaultdict(UserProgress)
    
    def calculate_progress(self, done: int, total: int, user_id: int, uploader: str = "ShuklaLib") -> str:
        user_data = self.user_progress[user_id]
        percent = (done / total) * 100
        progress_bar = "♦" * int(percent // 10) + "◇" * (10 - int(percent // 10))
        done_mb, total_mb = done / (1024**2), total / (1024**2)
        
        # Calculate speed and ETA
        speed = max(0, done - user_data.previous_done)
        elapsed_time = max(0.1, time.time() - user_data.previous_time)
        speed_mbps = (speed * 8) / (1024**2 * elapsed_time) if elapsed_time > 0 else 0
        eta_seconds = ((total - done) / speed) if speed > 0 else 0
        eta_min = eta_seconds / 60
        
        # Update progress
        user_data.previous_done = done
        user_data.previous_time = time.time()
        
        return (
            f"╭──────────────────╮\n"
            f"│     **__{uploader} ⚡ Uploader__**\n"
            f"├──────────\n"
            f"│ {progress_bar}\n\n"
            f"│ **__Progress:__** {percent:.2f}%\n"
            f"│ **__Done:__** {done_mb:.2f} MB / {total_mb:.2f} MB\n"
            f"│ **__Speed:__** {speed_mbps:.2f} Mbps\n"
            f"│ **__ETA:__** {eta_min:.2f} min\n"
            f"╰──────────────────╯\n\n"
            f"**__Powered by  @shuklabots__**"
        )

class CaptionFormatter:
    """Advanced caption processing with markdown to HTML conversion"""
    
    @staticmethod
    async def markdown_to_html(caption: str) -> str:
        """Convert markdown formatting to HTML"""
        if not caption:
            return ""
        
        replacements = [
            (r"^> (.*)", r"<blockquote>\1</blockquote>"),
            (r"```(.*?)```", r"<pre>\1</pre>"),
            (r"`(.*?)`", r"<code>\1</code>"),
            (r"\*\*(.*?)\*\*", r"<b>\1</b>"),
            (r"\*(.*?)\*", r"<b>\1</b>"),
            (r"__(.*?)__", r"<i>\1</i>"),
            (r"_(.*?)_", r"<i>\1</i>"),
            (r"~~(.*?)~~", r"<s>\1</s>"),
            (r"\|\|(.*?)\|\|", r"<details>\1</details>"),
            (r"\[(.*?)\]\((.*?)\)", r'<a href="\2">\1</a>')
        ]
        
        result = caption
        for pattern, replacement in replacements:
            result = re.sub(pattern, replacement, result, flags=re.MULTILINE | re.DOTALL)
        
        return result.strip()

async def copy_to_log(result):
    if not LOG_GROUP or result.chat.id == LOG_GROUP:
        return
    try:
        await result.copy(LOG_GROUP)
    except Exception:
        logging.exception("Delivery succeeded, but LOG_GROUP copy failed. Check bot permissions and ID.")


class FileOperations:
    """File operations with enhanced error handling"""
    def __init__(self, config: BotConfig, db: DatabaseManager):
        self.config = config
        self.db = db
    
    @asynccontextmanager
    async def safe_file_operation(self, file_path: str):
        """Safe file operations with automatic cleanup"""
        try:
            yield file_path
        finally:
            await self._cleanup_file(file_path)
    
    async def _cleanup_file(self, file_path: str):
        """Safely remove file"""
        if file_path and os.path.exists(file_path):
            try:
                await asyncio.to_thread(os.remove, file_path)
                parent = Path(file_path).parent
                if parent.name.startswith("meen-td-"):
                    parent.rmdir()
            except Exception as e:
                print(f"Error removing file {file_path}: {e}")
    
    async def process_filename(self, file_path: str, user_id: int) -> str:
        """Process filename with user preferences"""
        delete_words = set(self.db.get_user_data(user_id, "delete_words", []))
        replacements = self.db.get_user_data(user_id, "replacement_words", {})
        rename_tag = self.db.get_user_data(user_id, "rename_tag", "")
        
        path = Path(file_path)
        name = path.stem
        extension = path.suffix.lstrip('.')
        
        if name.startswith(f"{user_id}_"):
            name = name.replace(f"{user_id}_", "", 1)
        
        name = re.sub(r'^\d+_', '', name)
        
        # Process filename
        for word in delete_words:
            name = name.replace(word, "")
        
        for word, replacement in replacements.items():
            name = name.replace(word, replacement)
        
        # Normalize extension for videos
        if extension.lower() in self.config.VIDEO_EXTS and extension.lower() not in ['mp4']:
            extension = 'mp4'
        
        tag_str = f" {rename_tag}" if rename_tag else ""
        new_name = f"{name.strip()}{tag_str}.{extension}"
        if Path(new_name).name != new_name or new_name in (".", ".."):
            raise ValueError("Rename settings must produce a filename without folders")
        new_path = path.parent / new_name
        
        await asyncio.to_thread(os.rename, file_path, new_path)
        return str(new_path)
    
    async def split_large_file(self, file_path: str, app_client, sender: int, target_chat_id: int, caption: str, topic_id: Optional[int] = None):
        """Split large files into smaller parts"""
        if not os.path.exists(file_path):
            raise FileNotFoundError(file_path)

        file_size = os.path.getsize(file_path)
        start_msg = await app_client.send_message(
            sender, f"ℹ️ File size: {file_size / (1024**2):.2f} MB\n🔄 Splitting and uploading..."
        )

        part_number = 0
        base_path = Path(file_path)
        
        try:
            async with aiofiles.open(file_path, mode="rb") as f:
                while True:
                    chunk = await f.read(self.config.PART_SIZE)
                    if not chunk:
                        break

                    part_file = str(base_path.with_name(f"{base_path.stem}.part{part_number:03d}{base_path.suffix}"))

                    async with aiofiles.open(part_file, mode="wb") as part_f:
                        await part_f.write(chunk)

                    part_caption = f"{caption}\n\n**Part: {part_number + 1}**" if caption else f"**Part: {part_number + 1}**"
                    
                    try:
                        edit_msg = await app_client.send_message(target_chat_id, f"⬆️ Uploading part {part_number + 1}...")
                        result = await app_client.send_document(
                            target_chat_id,
                            document=part_file,
                            caption=part_caption,
                            reply_to_message_id=topic_id,
                            progress=progress_bar,
                            progress_args=("╭──────────────╮\n│ **__Pyro Uploader__**\n├────────", edit_msg, time.time())
                        )
                        await copy_to_log(result)
                        with suppress(RPCError):
                            await edit_msg.delete()
                    finally:
                        if os.path.exists(part_file):
                            os.remove(part_file)
                    
                    part_number += 1

        finally:
            with suppress(RPCError):
                await start_msg.delete()
            await self._cleanup_file(file_path)

class SmartTelegramBot:
    """Main bot class with all functionality"""
    def __init__(self):
        self.config = BotConfig()
        self.db = DatabaseManager(MONGODB_CONNECTION_STRING, self.config.DB_NAME, self.config.COLLECTION_NAME)
        self.media_processor = MediaProcessor(self.config)
        self.progress_manager = ProgressManager()
        self.file_ops = FileOperations(self.config, self.db)
        self.caption_formatter = CaptionFormatter()
        
        # User session management
        self.user_sessions: Dict[int, str] = {}
        self.pending_photos: Set[int] = set()
        self.user_chat_ids: Dict[int, str] = {}
        self.user_rename_prefs: Dict[str, str] = {}
        self.user_caption_prefs: Dict[str, str] = {}
        
        # Pro userbot reference
        self.pro_client = pro
        print(f"Pro client available: {'Yes' if self.pro_client else 'No'}")
    
    def get_thumbnail_path(self, user_id: int, fallback_thumb: Optional[str] = None) -> Optional[str]:
        """Get user's custom thumbnail path, or fallback to original downloaded thumbnail"""
        thumb_path = f'{user_id}.jpg'
        if os.path.exists(thumb_path):
            return thumb_path
        if fallback_thumb and os.path.exists(fallback_thumb):
            return fallback_thumb
        return None
    
    @staticmethod
    def _telegram_peer(value: Union[int, str]) -> Union[int, str]:
        """Telethon interprets numeric strings as phone numbers."""
        peer = str(value).strip()
        if re.fullmatch(r"-?[0-9]+", peer) and int(peer):
            return int(peer)
        if isinstance(value, str) and re.fullmatch(r"@?[a-zA-Z][a-zA-Z0-9_]*", peer):
            return peer
        raise ValueError("Expected a nonzero Telegram ID or username, not a phone number")

    def parse_target_chat(self, target: str) -> Tuple[int, Optional[int]]:
        """Parse chat ID and topic ID from target string"""
        chat, separator, topic = str(target).strip().partition("/")
        chat_id = int(self._telegram_peer(chat))
        if not separator:
            return chat_id, None
        if not topic.isdecimal() or int(topic) <= 0:
            raise ValueError("Expected a positive topic ID")
        return chat_id, int(topic)
    
    async def process_user_caption(self, original_caption: str, user_id: int) -> str:
        """Process caption with user preferences"""
        custom_caption = self.user_caption_prefs.get(str(user_id), "") or self.db.get_user_data(user_id, "custom_caption", "")
        delete_words = set(self.db.get_user_data(user_id, "delete_words", []))
        replacements = self.db.get_user_data(user_id, "replacement_words", {})
        
        # Process original caption
        processed = original_caption or ""
        
        # Remove delete words
        for word in delete_words:
            processed = processed.replace(word, "")
        
        # Apply replacements
        for word, replacement in replacements.items():
            processed = processed.replace(word, replacement)
        
        # Add custom caption
        if custom_caption:
            processed = f"{processed}\n\n{custom_caption}".strip()
        
        return processed if processed else None

    async def upload_with_pyrogram(self, file_path: str, user_id: int, target_chat_id: int, caption: str, topic_id: Optional[int] = None, edit_msg=None, orig_thumb: Optional[str] = None, video_meta: Optional[dict] = None):
        """Upload using Pyrogram with proper file type detection and original aspect ratio"""
        file_type = self.media_processor.get_file_type(file_path)
        thumb_path = self.get_thumbnail_path(user_id, orig_thumb)
        
        progress_args = ("╭──────────────╮\n│ **__Pyro Uploader__**\n├────────", edit_msg, time.time())
        
        try:
            if file_type == 'video':
                metadata = video_meta or {}
                if not metadata and 'video_metadata' in globals():
                    try:
                        metadata = video_metadata(file_path)
                    except:
                        metadata = {}
                
                width = metadata.get('width', 0)
                height = metadata.get('height', 0)
                duration = metadata.get('duration', 0)
                
                # 🔥 FIX: Screenshot in middle of video if no thumbnail is available
                if not thumb_path and 'screenshot' in globals():
                    try:
                        ss_time = duration // 2 if duration > 10 else (2 if duration > 2 else 0)
                        thumb_path = await screenshot(file_path, ss_time, user_id)
                    except:
                        pass
                
                # 🔥 FIX: Construct kwargs dynamically to prevent height crushing when dimensions are 0
                send_kwargs = {
                    "chat_id": target_chat_id,
                    "video": file_path,
                    "caption": caption,
                    "thumb": thumb_path,
                    "reply_to_message_id": topic_id,
                    "parse_mode": ParseMode.MARKDOWN,
                    "progress": progress_bar,
                    "progress_args": progress_args
                }
                if width > 0:
                    send_kwargs["width"] = width
                if height > 0:
                    send_kwargs["height"] = height
                if duration > 0:
                    send_kwargs["duration"] = duration

                result = await app.send_video(**send_kwargs)
                
            elif file_type == 'photo':
                result = await app.send_photo(
                    chat_id=target_chat_id,
                    photo=file_path,
                    caption=caption,
                    reply_to_message_id=topic_id,
                    parse_mode=ParseMode.MARKDOWN,
                    progress=progress_bar,
                    progress_args=progress_args
                )
                
            elif file_type == 'audio':
                result = await app.send_audio(
                    chat_id=target_chat_id,
                    audio=file_path,
                    caption=caption,
                    reply_to_message_id=topic_id,
                    parse_mode=ParseMode.MARKDOWN,
                    progress=progress_bar,
                    progress_args=progress_args
                )
                
            else:  # document
                result = await app.send_document(
                    chat_id=target_chat_id,
                    document=file_path,
                    caption=caption,
                    thumb=thumb_path,
                    reply_to_message_id=topic_id,
                    parse_mode=ParseMode.MARKDOWN,
                    progress=progress_bar,
                    progress_args=progress_args
                )
            
            # Copy to log group
            await copy_to_log(result)
            return result
            
        finally:
            if edit_msg:
                try:
                    await edit_msg.delete()
                except:
                    pass

    async def upload_with_telethon(self, file_path: str, user_id: int, target_chat_id: int, caption: str, topic_id: Optional[int] = None, edit_msg=None, orig_thumb: Optional[str] = None, video_meta: Optional[dict] = None):
        """Upload using Telethon (ShuklaLib) with enhanced features and original thumbnail/aspect ratio"""
        try:
            user_id = int(self._telegram_peer(user_id))
            target_chat_id = self._telegram_peer(target_chat_id)
            if edit_msg:
                with suppress(RPCError):
                    await edit_msg.delete()

            progress_message = await gf.send_message(user_id, "**__ShuklaLib ⚡ Uploading...__**")
            html_caption = await self.caption_formatter.markdown_to_html(caption)
            
            clean_filename = os.path.basename(file_path)
            uploaded = await fast_upload(
                gf, file_path,
                reply=progress_message,
                name=clean_filename,
                progress_bar_function=lambda done, total: self.progress_manager.calculate_progress(done, total, user_id, "ShuklaLib")
            )
            
            with suppress(Exception):
                await progress_message.delete()
            
            file_type = self.media_processor.get_file_type(file_path)
            attributes = [DocumentAttributeFilename(file_name=clean_filename)]
            
            thumb_path = self.get_thumbnail_path(user_id, orig_thumb)
            
            if file_type == 'video':
                metadata = video_meta or {}
                if not metadata and 'video_metadata' in globals():
                    try:
                        metadata = video_metadata(file_path)
                    except:
                        metadata = {}

                duration = metadata.get('duration', 0)
                width = metadata.get('width', 0)
                height = metadata.get('height', 0)

                # 🔥 FIX: Auto screenshot if no thumb
                if not thumb_path and 'screenshot' in globals():
                    try:
                        ss_time = duration // 2 if duration > 10 else (2 if duration > 2 else 0)
                        thumb_path = await screenshot(file_path, ss_time, user_id)
                    except:
                        pass
                
                attributes.append(DocumentAttributeVideo(
                    duration=int(duration),
                    w=int(width) if width > 0 else 0,
                    h=int(height) if height > 0 else 0,
                    supports_streaming=True
                ))
            
            # Send to target chat
            await gf.send_file(
                target_chat_id,
                uploaded,
                caption=html_caption,
                attributes=attributes,
                reply_to=topic_id,
                parse_mode='html',
                thumb=thumb_path
            )
            
        except Exception as exc:
            if LOG_GROUP:
                try:
                    await app.send_message(self._telegram_peer(LOG_GROUP), f"**ShuklaLib Upload Failed:** {exc}")
                except Exception:
                    logging.exception("Could not report ShuklaLib upload failure")
            raise

        # Delivery already succeeded. A log failure must not trigger a retry.
        if LOG_GROUP:
            try:
                log_chat_id = self._telegram_peer(LOG_GROUP)
                if log_chat_id != target_chat_id:
                    await gf.send_file(
                        log_chat_id,
                        uploaded,
                        caption=html_caption,
                        attributes=attributes,
                        parse_mode='html',
                        thumb=thumb_path
                    )
            except Exception:
                logging.exception("ShuklaLib delivered the file but could not copy it to LOG_GROUP")

    async def handle_large_file_upload(self, file_path: str, sender: int, edit_msg, caption: str):
        """Handle files larger than 2GB using pro client"""
        if not self.pro_client:
            await edit_msg.edit('**❌ 4GB upload not available - Pro client not configured**')
            return

        await edit_msg.edit('**✅ 4GB upload starting...**')
        
        target_chat_str = self.user_chat_ids.get(sender, str(sender))
        target_chat_id, _ = self.parse_target_chat(target_chat_str)
        
        file_type = self.media_processor.get_file_type(file_path)
        thumb_path = self.get_thumbnail_path(sender)
        
        progress_args = ("╭──────────────╮\n│ **__4GB Uploader ⚡__**\n├────────", edit_msg, time.time())
        
        try:
            if file_type == 'video':
                metadata = {}
                if 'video_metadata' in globals():
                    metadata = video_metadata(file_path)
                
                result = await self.pro_client.send_video(
                    LOG_GROUP,
                    video=file_path,
                    caption=caption,
                    thumb=thumb_path,
                    height=metadata.get('height', 0),
                    width=metadata.get('width', 0),
                    duration=metadata.get('duration', 0),
                    progress=progress_bar,
                    progress_args=progress_args
                )
            else:
                result = await self.pro_client.send_document(
                    LOG_GROUP,
                    document=file_path,
                    caption=caption,
                    thumb=thumb_path,
                    progress=progress_bar,
                    progress_args=progress_args
                )

            # Check if user is premium or free
            free_check = 0
            if 'chk_user' in globals():
                free_check = await chk_user(sender, sender)

            if free_check == 1:
                # Free user - send with protection
                reply_markup = InlineKeyboardMarkup([[
                    InlineKeyboardButton("💎 Get Premium to Forward", url="https://t.me/shuklaXDBot")
                ]])
                await app.copy_message(target_chat_id, LOG_GROUP, result.id, protect_content=True, reply_markup=reply_markup)
            else:
                # Premium user - send normally
                await app.copy_message(target_chat_id, LOG_GROUP, result.id)

        finally:
            with suppress(RPCError):
                await edit_msg.delete()

    async def handle_message_download(self, logged_in, sender: int, edit_id: int, msg_link: str, offset: int, message):
        """Main message processing function with enhanced error handling"""
        edit_msg = None
        file_path = None
        orig_thumb_path = None
        video_meta = {}
        
        try:
            stage = "link parsing"
            peer, number, story = td.parse_link(msg_link, None)
            public = isinstance(peer, str) and not peer.lstrip("-").isdigit()
            if not logged_in and (not public or story):
                await app.send_message(sender, "Please /login first.")
                return "stop"
            target_chat_str = self.user_chat_ids.get(sender, str(sender))
            target_chat_id, topic_id = self.parse_target_chat(target_chat_str)
            edit_msg = message
            with suppress(RPCError):
                edit_msg = await app.edit_message_text(sender, edit_id, "**📥 Downloading...**")
            stage = "source lookup"
            async with td.source(sender, logged_in) as source:
                if peer is None:  # Saved Messages belong to the logged-in account.
                    peer = source.account_id
                chat_id = await source.resolve(peer)
                if chat_id in self.db.get_protected_channels():
                    await app.send_message(sender, "❌ This channel is protected.")
                    return "stop"
                msg = await source.message(chat_id, number + offset, story)
                media_type = msg.kind
                if media_type == "text":
                    stage = "text delivery"
                    if self.db.get_user_data(sender, "forward_text", True):
                        result = await app.send_message(target_chat_id, msg.text, reply_to_message_id=topic_id)
                        await copy_to_log(result)
                        return "sent"
                    return "skipped"
                if media_type == "video":
                    video_meta = {k: msg.metadata.get(k, 0) for k in ("width", "height", "duration")}
                    thumb = msg.metadata.get("thumbnail")
                    if thumb:
                        try:
                            orig_thumb_path = await source.thumbnail(thumb["file"])
                        except td.FloodLimit:
                            raise
                        except Exception:
                            logging.warning("Original thumbnail unavailable")
                progress_args = ("**Downloading...**", edit_msg, time.time())
                stage = "download"
                file_path = await source.transfer(msg, progress=progress_bar, args=progress_args)

            stage = "upload"
            file_size = os.path.getsize(file_path)
            if public:
                custom = self.user_caption_prefs.get(str(sender), "")
                caption = await self._format_caption_with_custom(msg.caption, sender, custom)
            else:
                caption = await self.process_user_caption(msg.caption, sender)
            upload_method = self.db.get_user_data(sender, "upload_method", DEFAULT_UPLOAD_METHOD)
            if upload_method == "TDLib" and file_size <= self.config.SIZE_LIMIT:
                if media_type not in ("voice_note", "video_note", "sticker"):
                    file_path = await self.file_ops.process_filename(file_path, sender)
                await td_upload.upload(msg, file_path, target_chat_id, topic_id, caption,
                                       self.get_thumbnail_path(sender, orig_thumb_path), edit_msg, LOG_GROUP)
                return "sent"
            if media_type in ("voice_note", "video_note", "sticker"):
                send = {"voice_note": app.send_voice, "video_note": app.send_video_note,
                        "sticker": app.send_sticker}[media_type]
                result = await send(target_chat_id, file_path, reply_to_message_id=topic_id)
                await copy_to_log(result)
                return "sent"
            file_path = await self.file_ops.process_filename(file_path, sender)

            # Handle photos separately
            if media_type == "photo":
                result = await app.send_photo(target_chat_id, file_path, caption=caption, reply_to_message_id=topic_id)
                await copy_to_log(result)
                return "sent"
            
            # Check file size and handle accordingly
            if file_size > self.config.SIZE_LIMIT:
                free_check = 0
                if 'chk_user' in globals():
                    free_check = await chk_user(chat_id, sender)
                
                if free_check == 1 or not self.pro_client:
                    # Split file for free users or when pro client unavailable
                    with suppress(RPCError):
                        await edit_msg.delete()
                    await self.file_ops.split_large_file(file_path, app, sender, target_chat_id, caption, topic_id)
                    return "sent"
                else:
                    # Use 4GB uploader
                    await self.handle_large_file_upload(file_path, sender, edit_msg, caption)
                    return "sent"
            
            # Regular upload
            if upload_method == "Telethon" and gf:
                await self.upload_with_telethon(file_path, sender, target_chat_id, caption, topic_id, edit_msg, orig_thumb=orig_thumb_path, video_meta=video_meta)
            else:
                await self.upload_with_pyrogram(file_path, sender, target_chat_id, caption, topic_id, edit_msg, orig_thumb=orig_thumb_path, video_meta=video_meta)
                    
            return "sent"
        except (td.FloodLimit, FloodWait):
            raise
        except td.LoginRequired:
            await app.send_message(sender, "Your download session is unavailable. Use /login.")
            return "stop"
        except td.MessageUnavailable:
            await app.send_message(sender, f"Message {number + offset} is missing or inaccessible. "
                                           "Check the link and the connected account's access.")
            return "skipped"
        except PeerIdInvalid:
            logging.exception("Pyrogram peer lookup failed during %s", stage)
            await app.send_message(sender, "Telegram could not resolve the delivery chat. "
                                           "Check the target ID in /settings and the bot's access.")
            return "stop"
        except (ChannelBanned, ChannelInvalid, ChannelPrivate, ChatIdInvalid, ChatInvalid):
            await app.send_message(sender, f"Chat access denied during {stage}. Check chat permissions.")
        except Exception:
            logging.exception("Telegram operation failed during %s", stage)
            await app.send_message(sender, f"Failed during {stage}. Check the source or destination permissions.")
        finally:
            # Cleanup
            if file_path:
                await self.file_ops._cleanup_file(file_path)
            if orig_thumb_path:
                await self.file_ops._cleanup_file(orig_thumb_path)
            gc.collect()
        return "failed"

    async def _format_caption_with_custom(self, original_caption: str, sender: int, custom_caption: str) -> str:
        """Format caption with user preferences"""
        delete_words = set(self.db.get_user_data(sender, "delete_words", []))
        replacements = self.db.get_user_data(sender, "replacement_words", {})
        
        processed = original_caption
        for word in delete_words:
            processed = processed.replace(word, '  ')
        
        for word, replace_word in replacements.items():
            processed = processed.replace(word, replace_word)
        
        if custom_caption:
            return f"{processed}\n\n__**{custom_caption}**__" if processed else f"__**{custom_caption}**__"
        return processed

    async def send_settings_panel(self, chat_id: int, user_id: int, edit_msg=None):
        """Send enhanced settings panel"""
        forward_text = self.db.get_user_data(user_id, "forward_text", True)
        text_status = "✅ ON" if forward_text else "❌ OFF"
        
        buttons = [
            [Button.inline("Set Chat ID", b'setchat'), Button.inline("Set Rename Tag", b'setrename')],
            [Button.inline("Caption", b'setcaption'), Button.inline("Replace Words", b'setreplacement')],
            [Button.inline("Remove Words", b'delete'), Button.inline("Reset All", b'reset')],
            [Button.inline("Session Login", b'addsession'), Button.inline("Logout", b'logout')],
            [Button.inline("Set Thumbnail", b'setthumb'), Button.inline("Remove Thumbnail", b'remthumb')],
            [Button.inline(f"Forward Text: {text_status}", b'toggle_text'), Button.inline("Upload Method", b'uploadmethod')],
            [Button.inline("PDF Watermark", b'pdfwt'), Button.inline("Video Watermark", b'watermark')],
            [Button.url("Report Issues", "https://t.me/shuklaXDBot")]
        ]
        
        message = (
            "🛠 **Advanced Settings Panel**\n\n"
            "Customize your bot experience with these options:\n"
            "• Configure upload methods\n"
            "• Set custom captions and rename tags\n"
            "• Manage word filters and replacements\n"
            "• Handle thumbnails and watermarks\n"
            "• Toggle text message forwarding\n\n"
            "Select an option to get started!"
        )
        
        if edit_msg:
            await edit_msg.edit(message, buttons=buttons)
        else:
            await gf.send_file(chat_id, file=self.config.SETTINGS_PIC, caption=message, buttons=buttons)

# Initialize the main bot instance
telegram_bot = SmartTelegramBot()

# Event Handlers
@gf.on(events.NewMessage(incoming=True, pattern='/settings'))
async def settings_command_handler(event):
    """Handle /settings command"""
    await telegram_bot.send_settings_panel(event.chat_id, event.sender_id)

@gf.on(events.CallbackQuery)
async def callback_query_handler(event):
    """Enhanced callback query handler with all features"""
    user_id = event.sender_id
    data = event.data
    
    # Toggle text forwarding
    if data == b'toggle_text':
        current_status = telegram_bot.db.get_user_data(user_id, "forward_text", True)
        telegram_bot.db.save_user_data(user_id, "forward_text", not current_status)
        await telegram_bot.send_settings_panel(event.chat_id, user_id, edit_msg=event)

    # Upload method selection
    elif data == b'uploadmethod':
        current_method = telegram_bot.db.get_user_data(user_id, "upload_method", DEFAULT_UPLOAD_METHOD)
        pyro_check = " ✅" if current_method == "Pyrogram" else ""
        td_check = " ✅" if current_method == "TDLib" else ""
        tele_check = " ✅" if current_method == "Telethon" else ""
        
        buttons = [
            [Button.inline(f"Pyrogram v2{pyro_check}", b'pyrogram')],
            [Button.inline(f"ShuklaLib v1 ⚡{tele_check}", b'telethon')],
            [Button.inline(f"TDLib{td_check}", b'tdlib')]
        ]
        await event.edit(
            "📤 **Choose Upload Method:**\n\n"
            "**Pyrogram v2:** Standard, reliable uploads\n"
            "**ShuklaLib v1 ⚡** uses Telethon.\n"
            "**TDLib** uploads through the bot account.",
            buttons=buttons
        )

    elif data == b'tdlib':
        telegram_bot.db.save_user_data(user_id, "upload_method", "TDLib")
        await event.edit("✅ Upload method set to **TDLib**")

    elif data == b'pyrogram':
        telegram_bot.db.save_user_data(user_id, "upload_method", "Pyrogram")
        await event.edit("✅ Upload method set to **Pyrogram v2**")

    elif data == b'telethon':
        telegram_bot.db.save_user_data(user_id, "upload_method", "Telethon")
        await event.edit("✅ Upload method set to **ShuklaLib v1 ⚡**\n\nThanks for helping us test this advanced library!")

    # Session management
    elif data == b'logout':
        if td.user_lock(user_id).locked():
            await event.respond("A login or download is in progress. Send /cancel first, then try logging out.")
            return
        user_data = await odb.get_data(user_id)
        was_logged_in = bool(user_data and user_data.get("session")) or td.user_path(user_id).is_dir()
        await odb.remove_session(user_id)
        message = "✅ Logged out successfully!" if was_logged_in else "❌ You are not logged in."
        await event.respond(message)

    elif data == b'addsession':
        await event.respond("Use /login in private chat to connect Telegram.")

    elif data == b'setchat':
        telegram_bot.user_sessions[user_id] = 'setchat'
        await event.respond("💬 **Set Target Chat**\n\nSend the chat ID where files should be sent:")

    elif data == b'setrename':
        telegram_bot.user_sessions[user_id] = 'setrename'
        await event.respond("🏷 **Set Rename Tag**\n\nSend the tag to append to filenames:")

    elif data == b'setcaption':
        telegram_bot.user_sessions[user_id] = 'setcaption'
        await event.respond("📝 **Set Custom Caption**\n\nSend the caption to add to all files:")

    elif data == b'setreplacement':
        telegram_bot.user_sessions[user_id] = 'setreplacement'
        await event.respond(
            "🔄 **Word Replacement**\n\n"
            "Send replacement rules in format:\n"
            "`'OLD_WORD' 'NEW_WORD'`\n\n"
            "Example: `'sample' 'example'`"
        )

    elif data == b'delete':
        telegram_bot.user_sessions[user_id] = 'deleteword'
        await event.respond(
            "🗑 **Delete Words**\n\n"
            "Send words separated by spaces to remove them from captions/filenames:"
        )

    # Thumbnail management
    elif data == b'setthumb':
        telegram_bot.pending_photos.add(user_id)
        await event.respond("🖼 **Set Thumbnail**\n\nSend a photo to use as thumbnail for videos:")

    elif data == b'remthumb':
        thumb_path = f'{user_id}.jpg'
        if os.path.exists(thumb_path):
            os.remove(thumb_path)
            await event.respond('✅ Thumbnail removed successfully!')
        else:
            await event.respond("❌ No thumbnail found to remove.")

    # Watermark features (placeholder)
    elif data == b'pdfwt':
        await event.respond("🚧 **PDF Watermark**\n\nThis feature is under development...")

    elif data == b'watermark':
        await event.respond("🚧 **Video Watermark**\n\nThis feature is under development...")

    # Reset all settings
    elif data == b'reset':
        try:
            success = telegram_bot.db.reset_user_data(user_id)
            telegram_bot.user_chat_ids.pop(user_id, None)
            telegram_bot.user_rename_prefs.pop(str(user_id), None)
            telegram_bot.user_caption_prefs.pop(str(user_id), None)
            
            # Remove thumbnail
            thumb_path = f"{user_id}.jpg"
            if os.path.exists(thumb_path):
                os.remove(thumb_path)
            
            if success:
                await event.respond("✅ All settings reset successfully!\n\nUse /logout to remove session.")
            else:
                await event.respond("❌ Error occurred while resetting settings.")
        except Exception as e:
            await event.respond(f"❌ Reset failed: {e}")

@gf.on(events.NewMessage(func=lambda e: e.sender_id in telegram_bot.pending_photos))
async def thumbnail_handler(event):
    """Handle thumbnail upload"""
    user_id = event.sender_id
    if event.photo:
        bot = await td.client()
        photo = await bot.message(await bot.resolve(user_id), event.id)
        temp_path = await bot.transfer(photo)
        thumb_path = f'{user_id}.jpg'
        
        try:
            await asyncio.to_thread(shutil.copyfile, temp_path, thumb_path)
        finally:
            await telegram_bot.file_ops._cleanup_file(temp_path)
        await event.respond('✅ Thumbnail saved successfully!')
    else:
        await event.respond('❌ Please send a photo. Try again.')
    
    telegram_bot.pending_photos.discard(user_id)

@gf.on(events.NewMessage)
async def user_input_handler(event):
    """Handle user input based on current session state"""
    user_id = event.sender_id
    
    if user_id in td.authenticating:
        return
    if user_id in telegram_bot.user_sessions:
        if not event.text:
            await event.respond("❌ Please send a text message.")
            return
        session_type = telegram_bot.user_sessions[user_id]
        
        if session_type == 'setchat':
            try:
                chat_id = event.text.strip()
                telegram_bot.parse_target_chat(chat_id)
                telegram_bot.user_chat_ids[user_id] = chat_id
                await event.respond(f"✅ Target chat set to: `{chat_id}`")
            except ValueError:
                await event.respond("❌ Invalid chat ID format!")
                
        elif session_type == 'setrename':
            rename_tag = event.text.strip()
            telegram_bot.user_rename_prefs[str(user_id)] = rename_tag
            telegram_bot.db.save_user_data(user_id, "rename_tag", rename_tag)
            await event.respond(f"✅ Rename tag set to: **{rename_tag}**")
        
        elif session_type == 'setcaption':
            custom_caption = event.text.strip()
            telegram_bot.user_caption_prefs[str(user_id)] = custom_caption
            telegram_bot.db.save_user_data(user_id, "custom_caption", custom_caption)
            await event.respond(f"✅ Custom caption set to:\n\n**{custom_caption}**")

        elif session_type == 'setreplacement':
            match = re.match(r"'(.+)' '(.+)'", event.text)
            if not match:
                await event.respond("❌ **Invalid format!**\n\nUse: `'OLD_WORD' 'NEW_WORD'`")
            else:
                old_word, new_word = match.groups()
                delete_words = set(telegram_bot.db.get_user_data(user_id, "delete_words", []))
                
                if old_word in delete_words:
                    await event.respond(f"❌ '{old_word}' is in delete list and cannot be replaced.")
                else:
                    replacements = telegram_bot.db.get_user_data(user_id, "replacement_words", {})
                    replacements[old_word] = new_word
                    telegram_bot.db.save_user_data(user_id, "replacement_words", replacements)
                    await event.respond(f"✅ Replacement saved:\n**'{old_word}' → '{new_word}'**")

        elif session_type == 'deleteword':
            words_to_delete = event.text.split()
            delete_words = set(telegram_bot.db.get_user_data(user_id, "delete_words", []))
            delete_words.update(words_to_delete)
            telegram_bot.db.save_user_data(user_id, "delete_words", list(delete_words))
            await event.respond(f"✅ Words added to delete list:\n**{', '.join(words_to_delete)}**")
               
        # Clear session after handling
        del telegram_bot.user_sessions[user_id]

@gf.on(events.NewMessage(incoming=True, pattern='/lock'))
async def lock_channel_handler(event):
    """Handle channel locking command (owner only)"""
    if event.sender_id not in OWNER_ID:
        await event.respond("❌ You are not authorized to use this command.")
        return
    
    try:
        channel_id = int(event.text.split(' ')[1])
        success = telegram_bot.db.lock_channel(channel_id)
        
        if success:
            await event.respond(f"✅ Channel ID `{channel_id}` locked successfully.")
        else:
            await event.respond(f"❌ Failed to lock channel ID `{channel_id}`.")
    except (ValueError, IndexError):
        await event.respond("❌ **Invalid command format.**\n\nUse: `/lock CHANNEL_ID`")
    except Exception as e:
        await event.respond(f"❌ Error: {str(e)}")

# Main message handler function (integration point with existing get_msg function)
async def get_msg(logged_in, sender, edit_id, msg_link, i, message):
    """Main integration function - enhanced version of original get_msg"""
    return await telegram_bot.handle_message_download(logged_in, sender, edit_id, msg_link, i, message)

print("✅ Smart Telegram Bot initialized successfully!")
print(f"📊 Features loaded:")
print(f"   • Database: {'✅' if telegram_bot.db else '❌'}")
print(f"   • Pro Client (4GB): {'✅' if telegram_bot.pro_client else '❌'}")
print(f"   • Userbot: {'✅' if gf else '❌'}")
print(f"   • App Client: {'✅' if app else '❌'}")
