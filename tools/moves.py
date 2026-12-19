r"""Список приёмов SLUS-20407 и пояснения из ui\menu\skill.lst."""
from pathlib import Path
import re
import struct

from codec_ru import encode
from ps2_text import BASE


SOURCES = Path(__file__).resolve().parents[1] / 'sources'
TABLE = 0x111950
POINTERS = struct.Struct('<409I')
START, END = 0x11ffe0, 0x1220a0
RECORD = 64
TEXT = slice(7, 62)
COMMANDS = {
    b'Jump': encode('в прыжке'),
    b'or': encode('или'),
    b'(holdshort)': encode(' (зажать ненадолго)'),
    b'(hold)': encode(' (зажать)'),
    '｛hold｝'.encode('cp932'): b'\x81o' + encode('зажать') + b'\x81p',
    b'hold': encode(' (зажать)'),
}
COMMAND = re.compile(b'|'.join(map(re.escape, COMMANDS)))


def glossary(name):
    rows = (SOURCES / name).read_text('utf8').splitlines()[1:]
    result = {}
    for row in rows:
        original, translation = row.split('\t')
        if not translation or original in result:
            raise ValueError(row)
        result[original] = translation
    return result


def install(elf, skills):
    names = glossary('moves.tsv')
    notes = glossary('skill_notes.tsv')
    pointers = POINTERS.unpack_from(elf, TABLE)
    if len(skills) != RECORD * len(pointers):
        raise ValueError('Неожиданный размер skill.lst')
    # Одному сочетанию имени и кнопок могут соответствовать несколько приёмов.
    # Собираем строки заново внутри исходного блока, сохраняя общие ссылки.
    addresses = {}
    pool = bytearray()
    for ptr in sorted(set(pointers)):
        offset = ptr - BASE
        if not START <= offset < END:
            raise ValueError(f'Адрес приёма за пределами таблицы: {ptr:x}')
        addresses[ptr] = BASE + START + len(pool)
        original = bytes(elf[offset:elf.index(0, offset, END)])
        if original:
            key, command = original.split(b' ', 1)
            pool.extend(encode(names[key.decode('ascii')]) + b' ')
            pool.extend(COMMAND.sub(lambda m: COMMANDS[m[0]], command))
        pool.extend(bytes(4 - len(pool) % 4))
    if len(pool) > END - START:
        raise ValueError('Названия приёмов не помещаются в SLUS')
    elf[START:END] = pool.ljust(END - START, b'\0')
    POINTERS.pack_into(elf, TABLE, *(addresses[p] for p in pointers))

    count = 0
    for pos in range(0, len(skills), RECORD):
        row = skills[pos:pos+RECORD]
        raw, _, padding = bytes(row[TEXT]).partition(b'\0')
        if not raw:
            continue
        # Не перекодируем числа, разделители ударов серии и значки кнопок.
        damage = re.match(rb'damage:([0-9]+(?:\x87\x93[0-9]+)*(?:\x81\xe6)?)', raw)
        parts = []
        if damage:
            parts.append(encode('Урон ') + damage[1])
            raw = raw[damage.end():]
        note = raw.decode('cp932').strip()
        if note:
            # В игре код 81 DA обозначает кнопку, в CP932 это знак угла.
            parts.append(b'\x81\xda'.join(map(encode, notes[note].split('∠'))))
        text = b'  '.join(parts)
        if len(text) >= len(row[TEXT]) or any(padding):
            raise ValueError(f'Проверьте текст приёма {pos // RECORD}: {note}')
        row[TEXT] = text.ljust(len(row[TEXT]), b'\0')
        count += 1
    return count
