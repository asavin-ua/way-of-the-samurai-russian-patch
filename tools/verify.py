"""Check the translated CD against the clean USA CD, translation and sector checksums."""
import argparse
from pathlib import Path
import hashlib
import re
import struct

import build
import disc
import font
import menu
import moves
import ps2_text
from codec_ru import ALPHABET


def verify_messages(elf):
    # Само наличие русских строк в BIN не гарантирует, что игра их покажет.
    # Проверяем оба сравнения с LF и реальные строки по указателям игры.
    for offset, skip in ((0xe0bbc, 20), (0xe0be4, 3)):
        compare, branch = struct.unpack_from('<II', elf, offset)
        if compare != 0x3841000a or branch != 0x14200000 + skip:
            raise ValueError('Обработчик окна должен разделять строки только по LF')
    texts = {i: text for i, _, text in build.rows('interface.tsv')}
    for pointer, source, dest in ((0x10f820,0x11bb18,0x11bb18), (0x10f824,0x11bb20,0x11bb24)):
        address, = struct.unpack_from('<I', elf, pointer)
        pos = address - 0xfff80
        expected = build.encode(texts[source]) + b'\0'
        if pos != dest or len(expected)>12 or elf[pos:pos+len(expected)] != expected:
            raise ValueError(f'Неверная команда карты памяти по адресу {address:#x}')
    for x_load, x_save in ((0xc13bc, 0xc1414), (0xc1460, 0xc1494)):
        left, = struct.unpack_from('<I', elf, x_load)
        right, = struct.unpack_from('<I', elf, x_save)
        if (left, right) != (0x34068100, 0x34068890):
            raise ValueError('Неверные координаты команд карты памяти')
    addresses = struct.unpack_from('<53I', elf, 0x111590)
    for address in addresses:
        offset = address - 0xfff80
        if offset not in texts:
            raise ValueError(f'Отсутствует перевод окна {offset:x}')
        lines = elf[offset:elf.index(0, offset)].split(b'\n')
        expected = [build.encode(s) for s in texts[offset].split(r'\n')]
        if lines != expected or not all(lines) or len(lines)>16:
            raise ValueError(f'Неверные переносы в окне {offset:x}')
    print(f'Проверено сообщений карты памяти: {len(addresses)}')


def verify_loading_label(elf, slots, volume):
    label = elf[0x118578:elf.index(0, 0x118578)]
    if label != build.encode('Загрузка'):
        raise ValueError('Изменилась надпись на экране загрузки')
    width = 1.5 * (sum(volume[font.FNT+slots[c]+6]+2 for c in label) - 2)
    for address in (0x14d11c, 0x14d258):
        words = struct.unpack_from('<11I', elf, address - ps2_text.BASE)
        if (words[:4] != (0x3c023fc0, 0x44826000, 0x3c050022, 0x24a584f8)
                or words[4] != 0x24060000 + 0x8000 - width*8
                or words[6] != 0x24070000 + 0x7cc0 - 13*4
                or words[10] != 0x0c0521fc):
            raise ValueError(f'Неверный масштаб или положение «Загрузка» по адресу {address:#x}')
    print(f'«Загрузка» в обоих вызовах: масштаб 1,5×, ширина {width} пикс.')


def verify_weapon_labels(elf, slots, volume):
    # В паузе между началами Attribs и (+/-) 92 пикселя, при выборе меча 111.
    for ptr, room in ((0x10f774, 111), (0x111464, 92)):
        pos = struct.unpack_from('<I', elf, ptr)[0] - 0xfff80
        label = elf[pos:pos+9]
        if label != build.encode('Свойства') + b'\0':
            raise ValueError(f'Не найдена подпись «Свойства» по указателю {ptr:x}')
        if sum(volume[font.FNT+slots[c]+6]+2 for c in label[:-1]) > room-3:
            raise ValueError('Подпись «Свойства» перекрывает (+/-)')
    # От начала подписи до числа в самом тесном окне с пропорциональным
    # шрифтом. В создании героя от X=310 до рамки X=357 места больше.
    for offsets, room in (((0x11b868, 0x11d8c0), 38),   # Dur.
                          ((0x11b870, 0x11d8d0), 55),   # Life
                          ((0x11b878, 0x11d8d8), 55),   # Atk.
                          ((0x11b880, 0x11d8e0), 55)):  # Def.
        for pos in offsets:
            label = elf[pos:elf.index(0, pos)]
            # Функция 0x149480 прибавляет к ширине каждого знака 2 пикселя.
            width = sum(volume[font.FNT + slots[c] + 6] + 2 for c in label)
            if width + 4 > room:
                raise ValueError(f'Подпись оружия {pos:x} занимает {width} пикс. при лимите {room-4}')


def verify_notices(original, elf):
    # Уведомления о находках, здоровье и приёмах берутся из таблицы,
    # сообщения об оружии также встречаются по прямым адресам.
    table = struct.Struct('<14I')
    addresses = table.unpack_from(elf, 0x106e00)
    if addresses != table.unpack_from(original, 0x106e00):
        raise ValueError('Изменились указатели уведомлений')
    positions = {addr-0xfff80 for addr in addresses}
    positions.add(0x118e20)
    positions.update(i for i, _, _ in build.rows('interface.tsv') if 0x11afa0 <= i <= 0x11b0b0)
    for pos in positions:
        src = original[pos:original.index(0, pos)]
        dst = elf[pos:elf.index(0, pos)]
        pattern = rb'%[ds]|\d+|%|\r\n'
        if dst == src or re.findall(pattern, src) != re.findall(pattern, dst):
            raise ValueError(f'Проверьте числа, параметры и переносы уведомления {pos:x}')
    print(f'Проверено уведомлений: {len(positions)}')


def verify_keyboard(elf, slots):
    keys = elf[0x112080:elf.index(0, 0x112080)]
    if (keys != ps2_text.keyboard_bytes() or len(keys) != 90 or len(set(keys)) != 86
            or not set(ALPHABET.values()).issubset(keys)
            or any(c >= 128 or c in (0, 10, 13) or c not in slots for c in keys)):
        raise ValueError('Неверная раскладка или отсутствует знак клавиатуры')
    # Сверяем число рядов при движении вверх, вниз и при выводе символов.
    def immediate(pos):
        return struct.unpack_from('<H', elf, pos)[0]
    rows = len(keys)//15
    if (immediate(0xe9a78) != rows-1 or
            any(immediate(i) != rows for i in (0xe9a7c, 0xe9ac0, 0xe9d24)) or
            immediate(0xe9c6c) != (immediate(0xe9c10)+3)*8):
        raise ValueError('Курсор и раскладка клавиатуры не совпадают')


def verify_player_name(elf, volume):
    default = build.encode('Кэндзи') + b'\0'
    for pos in (0x118588, 0x1223d8):
        if not elf.startswith(default, pos):
            raise ValueError(f'Неверное имя по умолчанию по смещению {pos:x}')
    # Подпись героя и команда #PLAYERNAME используют штатные strcpy и sprintf.
    for address, target in ((0x179da0, 0x1d3b20), (0x17fd4c, 0x1d3440)):
        call = struct.unpack_from('<I', elf, address - ps2_text.BASE)[0]
        if call != (0x0c000000 | (target >> 2)):
            raise ValueError(f'Изменён вызов вывода имени по адресу {address:x}')
    # Читаем адрес формата из lui/addiu перед вызовом sprintf.
    hi, lo = (struct.unpack_from('<H', elf, p)[0] for p in (0x7fdbc, 0x7fdc8))
    pos = (hi << 16) + (lo if lo < 0x8000 else lo-0x10000) - ps2_text.BASE
    fmt = bytes(elf[pos:elf.index(0, pos)])
    keys = bytes(elf[0x112080:0x112080+90])
    if fmt != b'/)1 #PLAYERNAME | "%s";' or set(keys).intersection(b'\0"\\'):
        raise ValueError('Знак клавиатуры может прервать присваивание #PLAYERNAME')
    for name in ('Андрей', 'Йоши', 'Алёна', 'Кэндзи', 'й'*15):
        typed = build.encode(name)
        command = fmt % typed
        start = command.index(b'"')+1
        value = command[start:command.index(b'"', start)]
        if value != typed or not set(typed).issubset(keys):
            raise ValueError(f'Не удалось подставить имя {name}')
        for offset, greeting in ((0x5ccb043, r'Так это\nснова ты,'), (0x5ccb356, 'Привет,')):
            end = volume.index(b'"', offset)
            line = bytes(volume[offset:end]).rstrip(b' ')
            if (not volume.startswith(b'",#PLAYERNAME;', end)
                    or line % value != build.encode(greeting + r'\n' + name + '!')):
                raise ValueError(f'Ошибка в приветствии {offset:x} для имени {name}')
    print('Проверены обе подстановки имени в начале обучения')


def verify_casualty_list(volume):
    # В p04/e00 первое имя и продолжения с запятой хранятся отдельно.
    def field(offset):
        return bytes(volume[offset:volume.index(b'"', offset)])

    names = ('Сирэтоко', 'Мурасаки', 'Цубохати')
    first = (0x6164953, 0x61649a5, 0x6164a62)
    following = (None, 0x61649f6, 0x6164acf)
    for flags in range(1, 8):
        selected = [i for i in range(3) if flags & (1 << i)]
        line = field(first[selected[0]]) + b''.join(field(following[i]) for i in selected[1:])
        message = field(0x6164906) + line + field(0x6164af1)
        parts = [part.strip(b' ') for part in message.split(b'\\n')]
        expected = build.encode(', '.join(names[i] for i in selected))
        if len(parts) != 3 or not all(parts) or parts[1] != expected:
            raise ValueError(f'Ошибка в списке погибших p04/e00, флаги {flags:03b}')
    print('Проверены 7 вариантов списка погибших в p04/e00')


def verify_tutorial_bubbles(volume, slots):
    # Оценка по снимкам при ширине 640. Учитываем и пробелы заполнения.
    for pos in (0x5ccbbc6, 0x5ccbcec):
        cmd = re.search(rb'\$CB0 #CHID_TEACHER,(\d+),50;\$TeacherSay "$', volume[pos-50:pos])
        if not cmd:
            raise ValueError(f'Не найдена команда окна {pos:x}')
        left = int(cmd[1])
        for line in volume[pos:volume.index(b'"', pos)].split(b'\\n'):
            codes = re.findall(rb'[\x81-\x9f].|.', line, re.S)
            width = sum(12 if c == b' ' else volume[font.FNT+slots[int.from_bytes(c, 'big')]+6]+2
                        for c in codes)
            if left+width+16 > 640:
                raise ValueError(f'Окно {pos:x} может выйти за правый край экрана')


def verify_font(original, volume, elf):
    stock = dict(font.pointers(original))
    slots = dict(font.pointers(volume))
    verify_keyboard(elf, slots)
    verify_player_name(elf, volume)
    verify_tutorial_bubbles(volume, slots)
    verify_loading_label(elf, slots, volume)
    verify_weapon_labels(elf, slots, volume)
    # 15 знаков должны помещаться даже в имени из самых широких букв.
    limit = max(original[font.FNT+stock[c]+6] for c in range(ord('A'),ord('Z')+1))
    for ch, code in ALPHABET.items():
        if volume[font.FNT+slots[code]+6] > limit:
            raise ValueError(f'Буква {ch} шире исходного поля имени')
    for ch, latin in font.SHARED.items():
        if ch.isupper() and slots[font.WIDE+font.UPPER.index(ch)] != stock[0x8260+latin-65]:
            raise ValueError(f'Неверная широкая буква {ch}')
    occupied = set()
    for code, ptr in stock.items():
        if 0x829f<=code<=0x82f1 or code in font.CUSTOM.values():
            continue
        start = font.FNT+ptr
        if slots.get(code)!=ptr or original[start:start+8]!=volume[start:start+8]:
            raise ValueError(f'Изменена ячейка шрифта {code:x}')
        x,y,w,h = struct.unpack_from('<HHxxBB',original,start)
        occupied.update((x+col,y+row) for col in range(w) for row in range(h))
    # Сравниваем полубайты пикселей, в том числе на границах ячеек.
    for px,py in occupied:
        i = font.PIM+py*256+px//2
        if (original[i]^volume[i]) & (15 << (4*(px%2))):
            raise ValueError(f'Изменён исходный символ в точке {px}, {py}')
    masks = dict(line.split('\t') for line in font.GLYPHS.read_text('utf8').splitlines())
    for ch, wide, x, y, w, h in font.cells(volume):
        area = {(x+col,y+row) for col in range(w) for row in range(h)}
        if occupied & area or x+w>512 or y+h>512 or w<7 or h<17:
            raise ValueError(f'Размер или пересечение символа {ch}')
        occupied.update(area)
        pixels = [(volume[font.PIM+py*256+px//2] >> (4*(px%2))) & 15
                  for py in range(y,y+h) for px in range(x,x+w)]
        if not any(pixels) or pixels!=list(map(int,masks[ch+str(wide)])):
            raise ValueError(f'Неверный растр буквы {ch}')
    print('Проверены оба регистра кириллицы, широкие прописные, латиница и клавиатура')


def verify_moves(old, elf, before, after):
    if old[0x11da18:0x11da20] != elf[0x11da18:0x11da20]:
        raise ValueError('Изменена заглушка скрытых приёмов')
    commands = re.compile(rb'[\x81-\x9f].|\xa5|R1|\+')
    values = re.compile(rb'[\x81-\x9f].|R1|\+|\d+')
    def title(data, ptr):
        offset = ptr - ps2_text.BASE
        if not moves.START <= offset < moves.END:
            raise ValueError('Указатель вне блока названий приёмов')
        return bytes(data[offset:data.index(0, offset, moves.END)])

    a = dict(menu.resources(before))['skill']
    b = dict(menu.resources(after))['skill']
    for i in range(409):
        pos = 0x111950 + 4*i
        first, second = (title(data, struct.unpack_from('<I', data, pos)[0]) for data in (old,elf))
        if (bool(first) != bool(second) or (first and first == second)
                or commands.findall(first) != commands.findall(second)):
            raise ValueError(f'Неверное название или команда приёма {i}')
        left, right = (bytes(data[i*64:i*64+64]) for data in (a,b))
        src, dst = (line[7:62].split(b'\0', 1)[0] for line in (left,right))
        if (left[:7] != right[:7] or left[62:] != right[62:] or right[61]
                or bool(src) != bool(dst) or (src and src == dst)
                or values.findall(src.replace(b'\x81@',b' ')) != values.findall(dst)
                or src.startswith(b'damage:') != dst.startswith(build.encode('Урон '))):
            raise ValueError(f'Неверные данные или описание приёма {i}')
    print('Проверены 409 записей приёмов, команды и урон')


def verify_game_over(results):
    # Проверяем через дескрипторы игры, у GAME и OVER разные палитры.
    page = menu.Page(results['ui'])
    masks = menu.MASKS.read_text('ascii').splitlines()[1:]
    words = {(l.asset, l.text): (l, mask)
             for l, mask in zip(menu.labels(), masks, strict=True)
             if l.asset in ('ui', 'gameover')}
    for index, text in enumerate(('КОНЕЦ', 'ИГРЫ'), 5):
        label, mask = words['ui', text]
        other, copy = words['gameover', text]
        if (other.width, other.height, copy) != (label.width, label.height, mask):
            raise ValueError(f'Разные маски слова «{text}» на экранах гибели')
        x, y, w, h, clut = struct.unpack_from('<5H', results['ui_tcd'], 10*index)
        left = (w-label.width)//2
        for j in range(h):
            for i in range(w):
                level = 0
                if j < label.height and left <= i < left+label.width:
                    level = int(mask[j*label.width+i-left], 16)
                color = page.pixel(x+i, y+j)
                alpha = page.data[page.palette + (clut & 255)*64 + color*4 + 3]
                if abs(alpha - round(128*level/15)) > 5:
                    raise ValueError(f'Неверная прозрачность «{text}» в UI.pim')


def verify_rank_background(before, after, region):
    """Проверить кадр до появления подписей, включая сглаженные края букв."""
    page = menu.Page(before, first_layer=True)
    brightness = [sum(color[:3]) for color in page.palette_colors()]
    # На фоне исходного диска буквы темнее плашки, кромка рамки светлее.
    # Берём цвет заливки из свободной точки внутри каждой плашки.
    for name,left,top,right,bottom,count in (
            ('Samurai Index',62,32,138,66,814), ('Total',317,40,405,66,761),
            ('Title',94,121,167,150,498), ('Number of People You Killed',218,180,495,201,1745)):
        bg = page.pixel((left+right)//2,top)
        changed = 0
        for y in range(top,bottom):
            for x in range(left,right):
                address,_ = page.address(x,y)
                if brightness[before[address]] < brightness[bg]:
                    if after[address]!=bg or region[address]:
                        raise ValueError(f'Не очищен фон {name} в точке {x},{y}')
                    region[address] = 255
                    changed += 1
        if changed!=count:
            raise ValueError(f'Неверная область фоновой надписи {name}: {changed}')


def verify_results(results):
    labels = list(menu.labels())
    ranks = [l.text for l in labels if l.asset=='rank' and 23<=l.clut<=35]
    records = [l.text for l in labels if l.asset=='record' and 15<=l.clut<=27]
    if len(set(ranks))!=13 or ranks!=records or ranks[7]!='Шпана':
        raise ValueError('Не совпали звания в итогах и рекордах')
    page = menu.Page(results['rank'])
    if any(page.pixel(x,y) for x in range(832,903) for y in (60,61)):
        raise ValueError('Остались штрихи над «Итого»')
    expected = {f'{k}_{i}_text' for k,n in zip('ABCDE',(6,6,5,5,4)) for i in range(1,n+1)}
    if {l.asset for l in labels if l.face=='epilogue'}!=expected:
        raise ValueError('Неполный набор эпилогов')
    for i in range(1,7):
        lines = [l.text for l in labels if l.asset==f'ED_{i}']
        if len(lines)!=(2,2,5,4,6,2)[i-1] or lines[1]!=f'Концовка № {i}':
            raise ValueError(f'Проверьте карточку концовки {i}')
    masks = menu.MASKS.read_text('ascii').splitlines()[1:]
    for label, mask in zip(labels,masks,strict=True):
        if not label.asset.startswith('ED_'):
            continue
        page = menu.Page(results[label.asset])
        colors = page.palette_colors(label)
        left = (label.w-label.width)//2
        top = (label.h-label.height)//2
        for j in range(label.h):
            for i in range(label.w):
                x,y = i-left,j-top
                if (0<=x<label.width and 0<=y<label.height and mask[y*label.width+x]!='0'):
                    continue
                if colors[page.pixel(label.x+i,label.y+j)][1]>105:
                    raise ValueError(f'Светлый штрих вне текста {label.asset} {label.x+i},{label.y+j}')
    pages = [menu.Page(results[name]) for name in ('vs','ui_vs')]
    for l in labels:
        if l.asset!='ui_vs':
            continue
        if any(pages[0].pixel(x,y)!=pages[1].pixel(x,y)
               for y in range(l.y,l.y+l.h) for x in range(l.x,l.x+l.w)):
            raise ValueError(f'Не совпадают варианты надписи «{l.text}»')


def verify_labels(before, after):
    """Check each GS page via its block number, independently of Page.address."""
    originals = dict(menu.resources(before))
    results = dict(menu.resources(after))
    verify_game_over(results)
    verify_results(results)
    expected = bytearray(originals['menu_buki_tcd'])
    struct.pack_into('<HH',expected,204,51,16)
    if results['menu_buki_tcd'] != expected:
        raise ValueError('Неверный размер подписи «Жизнь»')
    if (menu.decompress_sim(results['katana_sim']) != results['katana']
            or results['katana'] == originals['katana']):
        raise ValueError('Проверьте заголовок «Выбор меча» в PIM и SIM')
    used = {}
    for label in menu.labels():
        page = menu.Page(results[label.asset])
        if label.asset not in used:
            used[label.asset] = bytearray(len(page.data))
        region = used[label.asset]
        for y in range(label.y,label.y+label.h):
            for x in range(label.x,label.x+label.w):
                if page.indexed8:
                    number = page.pages + y//64*(page.width//128) + x//128
                    block = ((x&16)>>4) | ((y&16)>>3) | ((x&32)>>3) | ((y&32)>>2) | ((x&64)>>2)
                    byte, shift = ((x&8)>>2) | ((y&2)>>1), 0
                else:
                    number = page.pages + y//128*(page.width//128) + x//128
                    block = ((y&16)>>4) | ((x&32)>>4) | ((y&32)>>3) | ((x&64)>>3) | ((y&64)>>2)
                    byte, shift = (x//8)%4, 4*((y//2)%2)
                column = (y//4)%4
                word = (x&7) ^ (4 if ((y//2)+column)%2 else 0)
                word += 8*(y%2)
                u = (block&1) | ((block>>1)&2) | ((block>>2)&4)
                v = ((block>>1)&1) | ((block>>2)&2)
                row = (number//(page.stride//64))*32 + 8*v + 2*column + word//8
                col = (number%(page.stride//64))*64 + 8*u + word%8
                address = page.offset+4*(row*page.stride+col)+byte
                bits = page.mask << shift
                if (address,shift)!=page.address(x,y) or region[address]&bits:
                    raise ValueError(f'Пересечение или неверный адрес {label.asset} {x},{y}')
                region[address] |= bits
        if not any(page.pixel(x,y)==label.fg for y in range(label.y,label.y+label.h)
                   for x in range(label.x,label.x+label.w)):
            raise ValueError(f'Пустая надпись {label.text}')
    for name,region in used.items():
        page = menu.Page(results[name])
        if name=='rank':
            verify_rank_background(originals[name],results[name],region)
        if name=='chara':
            for y in (*range(304,308),*range(350,370)):
                for x in range(220,266):
                    address,shift = page.address(x,y)
                    region[address] |= page.mask << shift
        if name=='menu_key':
            for y in (888,889):
                for x in range(24,232):
                    if page.pixel(x,y)!=page.pixel(20+x%2,y):
                        raise ValueError('Нарушена рамка заголовка управления')
                    address,shift = page.address(x,y)
                    region[address] |= page.mask << shift
        for i,(a,b) in enumerate(zip(originals[name],results[name],strict=True)):
            if (a^b)&~region[i]:
                raise ValueError(f'Изменение вне надписи {name} {i:x}')
    print(f'Проверено ресурсов меню: {len(used)}')


def verify_legend(original, volume):
    # Считаем вхождения по оригиналу, независимо от группировки адресов в TSV.
    prefix = b'$CAC 9,0,"'
    suffix = b'",#SAYSPEED2,1,1;'
    command = prefix + build.LEGEND + suffix
    positions = [m.start() + len(prefix) for m in re.finditer(re.escape(command), original)]
    if len(positions) != 26:
        raise ValueError('Не найдены все копии рассказа Тоёко о названии клана')
    lines = {i: (size, text) for i, size, text in build.rows('dialogue.tsv')}
    for i in positions:
        size, text = lines[i]
        body = volume[i:i+size]
        if (size != len(build.LEGEND) or b'"' in body or
                volume[i-len(prefix):i] != prefix or volume[i+size:i+size+len(suffix)] != suffix or
                [s.rstrip(b' ') for s in body.split(b'\\n')] != build.encode(text).split(b'\\n')):
            raise ValueError(f'Нарушена команда рассказа Тоёко по адресу {i:x}')


def verify(original, translated):
    old = build.source(original)
    binary, cue = build.input_pair(translated)
    if binary != cue.with_suffix('.bin') or binary.stat().st_size!=len(old):
        raise ValueError('Неверное имя или размер BIN')
    new = binary.read_bytes()
    items = disc.inventory(old)
    if items!=disc.inventory(new) or len(items)!=11:
        raise ValueError('Изменился каталог CD')
    files, stats = build.localize(old)
    allowed = set()
    for name, data in files.items():
        start, size = items[name]
        if disc.extract(new,start,size)!=data:
            raise ValueError(f'Не совпадают данные {name}')
        allowed.update(range(start,start+(size+2047)//2048))
        tail = size%2048
        if tail:
            pos = (start+size//2048)*disc.RAW+disc.START
            if old[pos+tail:pos+2048]!=new[pos+tail:pos+2048]:
                raise ValueError(f'Изменено заполнение {name}')
    changed = 0
    for pos in range(0,len(old),disc.RAW):
        a, b = old[pos:pos+disc.RAW], new[pos:pos+disc.RAW]
        if a==b:
            continue
        lba = pos//disc.RAW
        if lba not in allowed or a[:24]!=b[:24] or a[24:2072]==b[24:2072]:
            raise ValueError(f'Недопустимое изменение сектора {lba}')
        for sector in (a,b):
            if sector[2072:]!=disc.checksum(sector):
                raise ValueError(f'Ошибка EDC/ECC в секторе {lba}')
        changed += 1
    elf = files[disc.ELF]
    original_elf = disc.extract(old,*items[disc.ELF])
    verify_notices(original_elf, elf)
    if elf[0x1a20c:0x1a210]!=original_elf[0x1a20c:0x1a210] or b'/MOVIE/TUTOR2.PSS;1\0' not in elf:
        raise ValueError('Изменён режим CD или потеряна ссылка на TUTOR2.PSS')
    volume = files[disc.VOLUME]
    verify_casualty_list(volume)
    original_volume = disc.extract(old,94218,len(volume))
    verify_legend(original_volume, volume)
    verify_labels(original_volume, volume)
    verify_moves(original_elf, files[disc.ELF], original_volume, volume)
    verify_messages(files[disc.ELF])
    verify_font(original_volume, volume, files[disc.ELF])
    print(f'CD MODE2/2352: {len(items)} файлов, без изменений: {len(items)-len(files)}, изменено секторов: {changed}')
    print(stats)
    print('SHA-256:',hashlib.sha256(new).hexdigest())


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--result',type=Path,required=True)
    args = parser.parse_args()
    verify(args.input,args.result)
