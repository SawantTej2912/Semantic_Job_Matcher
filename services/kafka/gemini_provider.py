"""
Gemini Provider with multi-key rotation and optimized model selection.

This module provides a robust Gemini API client that:
- Rotates through multiple API keys on 429 errors
- Uses gemini-2.5-flash-lite for higher rate limits (30 RPM)
- Implements smart throttling between calls
"""
import os
import re
import time
import logging
from typing import List, Optional
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

# Smart throttling configuration
THROTTLE_DELAY = 2  # Seconds between consecutive API calls

# Track last API call time for throttling
_last_api_call_time = 0


class GeminiProvider:
    """
    Gemini API provider with multi-key rotation and smart throttling.
    
    Features:
    - Automatic key rotation on ResourceExhausted errors
    - Uses gemini-2.5-flash-lite (30 RPM free tier)
    - Smart throttling between calls
    """
    
    def __init__(self, api_keys: List[str]):
        """
        Initialize provider with multiple API keys.
        
        Args:
            api_keys: List of Gemini API keys for rotation
        """
        if not api_keys or not api_keys[0]:
            raise ValueError("At least one API key is required")
        
        self.api_keys = api_keys
        self.current_key_index = 0
        self.clients = {}
        
        # Initialize clients for all keys
        for i, key in enumerate(api_keys):
            if key:  # Only create client if key is not empty
                try:
                    self.clients[i] = genai.Client(api_key=key)
                    logger.info(f"✅ Initialized Gemini client for key #{i+1}")
                except Exception as e:
                    logger.warning(f"⚠️  Failed to initialize client for key #{i+1}: {e}")
        
        if not self.clients:
            raise ValueError("Failed to initialize any Gemini clients")
        
        logger.info(f"✅ GeminiProvider initialized with {len(self.clients)} API key(s)")
    
    def _wait_for_throttle(self):
        """Ensure minimum delay between API calls."""
        global _last_api_call_time
        current_time = time.time()
        time_since_last_call = current_time - _last_api_call_time
        
        if time_since_last_call < THROTTLE_DELAY:
            sleep_time = THROTTLE_DELAY - time_since_last_call
            logger.info(f"⏱️  Throttling: waiting {sleep_time:.1f}s before next API call...")
            time.sleep(sleep_time)
        
        _last_api_call_time = time.time()
    
    def _rotate_key(self):
        """Rotate to the next available API key."""
        old_index = self.current_key_index
        
        # Try next keys in rotation
        for _ in range(len(self.clients)):
            self.current_key_index = (self.current_key_index + 1) % len(self.api_keys)
            if self.current_key_index in self.clients:
                logger.warning(f"🔄 Rotating from key #{old_index+1} to key #{self.current_key_index+1}")
                return True
        
        logger.error("❌ All API keys exhausted!")
        return False
    
    def _is_rate_limit_error(self, error: Exception) -> bool:
        """Check if error is a rate limit error."""
        error_str = str(error)
        return ("429" in error_str or 
                "RESOURCE_EXHAUSTED" in error_str or 
                "quota" in error_str.lower() or
                "rate limit" in error_str.lower())

    @staticmethod
    def _parse_retry_delay_seconds(error: Exception) -> Optional[float]:
        """Parse 'Please retry in 18.16s' from Google API error text."""
        m = re.search(r"retry in ([\d.]+)\s*s", str(error), re.IGNORECASE)
        if m:
            return float(m.group(1))
        return None

    @staticmethod
    def _is_daily_quota_exhausted(error: Exception) -> bool:
        """True when free-tier *daily* generate/embed quota is hit (rotation will not help)."""
        s = str(error).lower().replace("_", "").replace("-", "")
        return "perday" in s or "requestsperday" in s
    
    def get_current_client(self) -> genai.Client:
        """Get the current active Gemini client."""
        if self.current_key_index not in self.clients:
            # Find first available client
            for i in self.clients:
                self.current_key_index = i
                break
        
        return self.clients[self.current_key_index]
    
    def generate_content(self, prompt: str, max_output_tokens: int = 1500, temperature: float = 0.3) -> str:
        """
        Generate content with automatic key rotation on rate limits.
        
        Uses gemini-2.5-flash-lite for higher rate limits (30 RPM).
        
        Args:
            prompt: The prompt to send to Gemini
            max_output_tokens: Maximum tokens in response
            temperature: Temperature for generation
            
        Returns:
            Generated text response
            
        Raises:
            Exception: If all keys are exhausted or other error occurs
        """
        # Free tier: daily caps are per Google Cloud *project*; extra API keys usually share the same quota.
        outer_cycles = 12
        last_rate_error: Optional[Exception] = None

        for cycle in range(outer_cycles):
            self._wait_for_throttle()
            n = len(self.clients)

            for attempt in range(n):
                try:
                    client = self.get_current_client()

                    response = client.models.generate_content(
                        model='models/gemini-2.5-flash-lite',
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=temperature,
                            max_output_tokens=max_output_tokens,
                        ),
                    )

                    return response.text.strip()

                except Exception as e:
                    last_rate_error = e
                    if not self._is_rate_limit_error(e):
                        raise

                    logger.warning(
                        f"⚠️  Rate limit hit on key #{self.current_key_index+1}: {e}"
                    )

                    if attempt < n - 1:
                        if self._rotate_key():
                            logger.info("🔄 Retrying with next key...")
                            continue

                    # All keys in this cycle hit rate limits. If it's a *daily* cap, only raise
                    # after every key was tried (keys may belong to different GCP projects).
                    if self._is_daily_quota_exhausted(e):
                        raise RuntimeError(
                            "Gemini free-tier daily quota for generate_content "
                            "(models/gemini-2.5-flash-lite) appears exhausted for every key tried. "
                            "If all keys are the same Google Cloud project, extra keys do not add "
                            "quota. Wait for reset, enable billing, or reduce usage. "
                        ) from e

                    # Short-term limits: backoff using server hint, then retry from first key.
                    delay = self._parse_retry_delay_seconds(e) or 25.0
                    logger.warning(
                        f"⏳ All keys rate-limited; sleeping {delay:.1f}s "
                        f"(cycle {cycle + 1}/{outer_cycles})..."
                    )
                    time.sleep(delay)
                    self.current_key_index = min(self.clients.keys())
                    break

        raise RuntimeError(
            "Gemini generate_content failed after retries (rate limits). "
            "Wait and retry, or reduce API usage. Last error: "
            + (str(last_rate_error) if last_rate_error else "unknown")
        )
    
    def embed_content(self, text: str) -> List[float]:
        """
        Generate embedding with automatic key rotation on rate limits.
        
        Args:
            text: Text to generate embedding for
            
        Returns:
            768-dimensional embedding vector
            
        Raises:
            Exception: If all keys are exhausted or other error occurs
        """
        outer_cycles = 12
        last_rate_error: Optional[Exception] = None

        for cycle in range(outer_cycles):
            self._wait_for_throttle()
            n = len(self.clients)

            for attempt in range(n):
                try:
                    client = self.get_current_client()

                    # Gemini API: use current embedding model (text-embedding-004 is not valid on v1beta).
                    result = client.models.embed_content(
                        model='gemini-embedding-001',
                        contents=text,
                        config=types.EmbedContentConfig(output_dimensionality=768),
                    )

                    return list(result.embeddings[0].values)

                except Exception as e:
                    last_rate_error = e
                    if not self._is_rate_limit_error(e):
                        raise

                    logger.warning(
                        f"⚠️  Rate limit hit on embedding with key #{self.current_key_index+1}: {e}"
                    )

                    if attempt < n - 1:
                        if self._rotate_key():
                            logger.info("🔄 Retrying embedding with next key...")
                            continue

                    if self._is_daily_quota_exhausted(e):
                        raise RuntimeError(
                            "Gemini free-tier daily quota for embeddings "
                            "(gemini-embedding-001) appears exhausted for every key tried. "
                            "Wait for reset, enable billing, or reduce calls."
                        ) from e

                    delay = self._parse_retry_delay_seconds(e) or 25.0
                    logger.warning(
                        f"⏳ All keys rate-limited on embed; sleeping {delay:.1f}s "
                        f"(cycle {cycle + 1}/{outer_cycles})..."
                    )
                    time.sleep(delay)
                    self.current_key_index = min(self.clients.keys())
                    break

        raise RuntimeError(
            "Gemini embed_content failed after retries (rate limits). Last error: "
            + (str(last_rate_error) if last_rate_error else "unknown")
        )


# Initialize global provider
def initialize_provider() -> Optional[GeminiProvider]:
    """
    Initialize Gemini provider from environment variables.
    
    Reads GEMINI_API_KEYS (comma-separated) or GEMINI_API_KEY (single key).
    
    Returns:
        GeminiProvider instance or None if no keys available
    """
    # Try to read multiple keys first
    keys_str = os.getenv("GEMINI_API_KEYS", "")
    
    if keys_str:
        # Parse comma-separated keys
        keys = [k.strip() for k in keys_str.split(",") if k.strip()]
    else:
        # Fallback to single key
        single_key = os.getenv("GEMINI_API_KEY", "")
        keys = [single_key] if single_key else []
    
    if not keys:
        logger.warning("⚠️  No Gemini API keys found in environment")
        return None
    
    try:
        provider = GeminiProvider(keys)
        return provider
    except Exception as e:
        logger.error(f"❌ Failed to initialize GeminiProvider: {e}")
        return None


# Global provider instance
gemini_provider = initialize_provider()
