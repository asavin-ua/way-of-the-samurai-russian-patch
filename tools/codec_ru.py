"""One byte per Russian letter. Leave digits, R1/L1 and format tokens intact."""
import re

# Одинаковые очертания берём прямо из латинского набора Samurai.fnt.
# Все буквы по-прежнему однобайтные, в том числе в 15-байтном поле имени.
UPPER = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
SHARED = dict(zip("АВЕКМНОРСТХаеорсух", b"ABEKMHOPCTXaeopcyx", strict=True))
CUSTOM = dict(zip("БГДЁЖЗИЙЛПУФЦЧШЩЪЫЬЭЮЯ"
                  "бвгдёжзийклмнптфцчшщъыьэюя",
                  [2,4,5,7,8,14,15,16,18,22,26,123,125,30,31,127,59,35,36,91,93,96,
                   1,3,6,21,11,38,23,24,39,17,28,19,20,29,25,42,60,61,62,94,58,27,12,124,126,95],
                  strict=True))
ALPHABET = SHARED | CUSTOM
QUOTES = {'«': b'\x84\x61', '»': b'\x84\x62'}
PAIRS = QUOTES | {'<<': QUOTES['«'], '>>': QUOTES['»'], 'II': b'II'}
BUTTONS = {name: name.encode('ascii') for name in ('START', 'SELECT')}
TEXT_PARTS = re.compile('|'.join(BUTTONS | PAIRS) + '|.', re.DOTALL)
CONTROL_CODES = re.compile(rb'@\d\d\d|%[ds]|[\x81-\x9f].|[RL][12]|START|SELECT')
ICONS = {"　":b"\x81@","×":b"\x81~","△":b"\x81\xa2","□":b"\x81\xa0","○":b"\x81\x9b",
         "↑":b"\x81\xaa","↓":b"\x81\xab","→":b"\x81\xa8","←":b"\x81\xa9"}

def encode(s):
    out = bytearray()
    for ch in TEXT_PARTS.findall(s):
        if ch in BUTTONS:
            out.extend(BUTTONS[ch])
        elif ch in PAIRS:
            out.extend(PAIRS[ch])
        elif ch in ICONS:
            out.extend(ICONS[ch])
        elif ch in ALPHABET:
            out.append(ALPHABET[ch])
        elif ch in "0123456789 /\\.,!?+-%()\"@sdnRL\r\n":
            out.append(ord(ch))
        else:
            raise ValueError(f"Недопустимый знак {ch!r} в {s!r}")
    return bytes(out)

def tokens(s):
    # Отдельная надпись Start обозначает кнопку, в предложениях start бывает глаголом.
    if s==b'Start':
        return [b'START']
    return [code for code in CONTROL_CODES.findall(s) if code not in QUOTES.values()]
