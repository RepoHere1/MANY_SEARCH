import os
import re

# Strict Base58 configuration
BASE58_ALPHABET = r"[1-9A-HJ-NP-Za-km-z]"
BASE58_PATTERNS = {
    "BTC_WIF_UNCOMPRESSED": rf"\b5{BASE58_ALPHABET}{{50}}\b",
    "BTC_WIF_COMPRESSED": rf"\b[KL]{BASE58_ALPHABET}{{51}}\b",
    "BTC_EXTENDED_PRIV": rf"\bxprv{BASE58_ALPHABET}{{107}}\b",
    "SOLANA_RAW_B58": rf"\b{BASE58_ALPHABET}{{87,88}}\b",
    "GENERIC_B58_SHORT": rf"\b{BASE58_ALPHABET}{{43,45}}\b",
}

# Simplified BIP39 Word List (20 most common start/end words to optimize search speeds)
BIP39_MARKERS = {
    "abandon", "ability", "able", "about", "above", "absent", "absorb", "abstract", 
    "abuse", "access", "word", "world", "worry", "worth", "wrap", "wreck", 
    "wrestle", "wrist", "write", "wrong", "yard", "year", "yellow", "youth", "zebra"
}

IGNORE_DIRS = {
    "Windows", "Program Files", "Program Files (x86)", "$Recycle.Bin", 
    "AppData\\Local\\Microsoft", "System Volume Information"
}
TARGET_EXTENSIONS = (".txt", ".json", ".key", ".cfg", ".ini", ".log", ".bak", ".csv", ".yaml", ".yml")

def check_bip39_phrase(text):
    clean_text = text.lower().strip()
    words = re.findall(r'\b[a-z]{3,8}\b', clean_text)
    if 12 <= len(words) <= 24:
        if words[0] in BIP39_MARKERS or words[-1] in BIP39_MARKERS:
            return " ".join(words)
    return None

def scan_file(file_path):
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            for line_num, line in enumerate(f, 1):
                # Search Base58 Keys
                for key_type, pattern in BASE58_PATTERNS.items():
                    matches = re.findall(pattern, line)
                    for match in matches:
                        print(f"[{key_type} FOUND] -> {file_path} (Line {line_num})")
                        print(f"Data: {match}\n" + "-"*40)
                
                # Search BIP39 Phrases
                phrase_found = check_bip39_phrase(line)
                if phrase_found:
                    print(f"[BIP39 PHRASE POTENTIAL] -> {file_path} (Line {line_num})")
                    print(f"Data: {phrase_found}\n" + "-"*40)
    except Exception:
        pass

def start_windows_scan(root_drive="C:\\"):
    print(f"Scanning {root_drive}... This takes time. Watch for outputs below:")
    for root, dirs, files in os.walk(root_drive):
        dirs[:] = [d for d in dirs if not any(ignored in os.path.join(root, d) for ignored in IGNORE_DIRS)]
        for file in files:
            if file.lower().endswith(TARGET_EXTENSIONS):
                scan_file(os.path.join(root, file))

if __name__ == "__main__":
    start_windows_scan("C:\\")
