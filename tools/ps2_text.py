"""Исправления вывода текста в SLUS_204.07 американского издания."""
import struct
from pathlib import Path

from codec_ru import ALPHABET


# Первый сегмент ELF загружается с файлового смещения 0x80 по адресу 0x100000.
BASE = 0x100000 - 0x80
KEYBOARD = Path(__file__).resolve().parents[1] / 'sources' / 'keyboard.txt'


def keyboard_bytes():
    rows = KEYBOARD.read_text('utf8').replace('␠', ' ').splitlines()
    keys = ''.join(rows)
    allowed = set(ALPHABET) | set("0123456789.,!?-+()/ ")
    if len(rows)!=6 or any(len(row)!=15 for row in rows) or sorted(keys)!=sorted([*allowed, *'.,!?']):
        raise ValueError('Ожидаются 6 рядов по 15 клавиш с двумя наборами .,!?')
    return bytes(ALPHABET.get(ch, ord(ch)) for ch in keys)


def install_keyboard(elf):
    start = 0x112080
    stock = (b'ABCDEFGHIJKLMNOPQRSTUVWXYZ,.;:abcdefghijklmnopqrstuvwxyz!?!?'
             b'0123456789_\'*&@()"#$%+-=/\\|~^ \0')
    if elf[start:start+len(stock)] != stock:
        raise ValueError('Не найдена клавиатура ввода имени')
    elf[start:start+len(stock)] = keyboard_bytes() + b'\0'


def prepare_sword_labels(elf):
    """Под Attribs отведено 8 байт, для «Свойства» с нулём нужно 9."""
    moved = {}
    for src, pointer, dest in ((0x11b888, 0x10f774, 0x11b8b4),
                               (0x11d8c8, 0x111464, 0x11d907)):
        if elf[src:src+8]!=b'Attribs\0' or any(elf[dest-1:dest+9]):
            raise ValueError('Изменилась таблица свойств оружия')
        replace_words(elf, BASE+pointer, (BASE+src,), (BASE+dest,))
        elf[dest:dest+8] = elf[src:src+8]
        moved[src] = dest
    return moved


def prepare_card_labels(elf):
    """Разделяем 24 байта Load и Save поровну, сохраняя начало следующей строки."""
    start = 0x11bb18
    pointers = 0x10f820
    if (elf[start:start+24] != b'Load\0\0\0\0Save' + bytes(12) or
            struct.unpack_from('<II', elf, pointers) != (BASE+start, BASE+start+8)):
        raise ValueError('Изменилась таблица команд карты памяти')
    elf[start+8:start+16] = b'\0\0\0\0Save'
    struct.pack_into('<I', elf, pointers+4, BASE+start+12)
    # Координаты X в шестнадцатых долях пикселя. Обе ветви отрисовки
    # (курсор на строке или вне её) используют одну пару указателей.
    for offset in (0xc13bc, 0xc1460):
        replace_words(elf, BASE+offset, (0x340682f0,), (0x34068100,))
    for offset in (0xc1414, 0xc1494):
        replace_words(elf, BASE+offset, (0x340689a0,), (0x34068890,))
    return {start+8: start+12}


def replace_words(elf, address, expected, words):
    offset = address - BASE
    block = struct.Struct(f'<{len(expected)}I')
    if block.unpack_from(elf, offset) != expected:
        raise ValueError(f'Неожиданные инструкции SLUS по адресу {address:#x}')
    block.pack_into(elf, offset, *words)


def install(elf):
    install_keyboard(elf)
    # Оба вызова 0x1487F0 для «Загрузка». Ширина без конечного интервала
    # 73 пикселя, центр по высоте на строке 13 маски. Единицы X и Y
    # у движка разные (16 и 8 соответственно).
    for address in (0x14d11c, 0x14d258):
        replace_words(elf, address, (0x3c023f80,), (0x3c023fc0,))  # f12 = 1.5
        replace_words(elf, address+0x10, (0x24067ce0,), (0x24067c94,))
        replace_words(elf, address+0x18, (0x24077cc0,), (0x24077c8c,))
    # Подпись «Жизнь» стала шире на 24 пикселя. Поднимаем её на 2 пикселя,
    # сдвигаем текущее значение, дробную черту и максимум на 24 пикселя.
    replace_words(elf, BASE+0xd91c0, (0x34078220,), (0x34078200,))
    for offset, word in ((0xd9220,0x24077be0), (0xd9260,0x24067fa0), (0xd92c4,0x24077fe0)):
        replace_words(elf, BASE+offset, (word,), (word+24*16,))
    # sprintf по адресу 0x17FD4C создаёт команду сценария. Апостроф
    # внутри имени («й» = 0x27) преждевременно закрывал строку.
    # Парсер 0x16BB00 принимает обе кавычки и ищет такую же закрывающую.
    # Двойной кавычки на русской клавиатуре нет.
    pos = 0x1197d0
    original = b"/)1 #PLAYERNAME | '%s';\0"
    if elf[pos:pos+len(original)] != original or b'"' in keyboard_bytes():
        raise ValueError('Проверьте разделители имени игрока в сценарии')
    elf[pos:pos+len(original)] = original.replace(b"'", b'"')

    # В сообщениях карты памяти только LF разделяет строки. Оба цикла
    # (копирование и пропуск переносов) раньше отбрасывали все коды < 32.
    # slti at,v0,32 / beq at,zero  ->  xori at,v0,10 / bne at,zero
    for address, distance in ((0x1e0b3c, 20), (0x1e0b64, 3)):
        replace_words(elf, address, (0x28410020, 0x10200000 | distance),
                      (0x3841000a, 0x14200000 | distance))
