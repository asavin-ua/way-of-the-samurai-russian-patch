"""Build a translation from the clean US disc and user-editable sources."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

from codec_ru import encode, tokens
import disc
import font
import menu
import moves
import ps2_text

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT/'sources'
CONFIG = json.loads((ROOT/'project.json').read_text('utf8'))
WORK = ROOT/'work'

# В рассказе Тоёко внутренняя пара кавычек не экранирована в оригинале.
# Вся фраза до запятой перед #SAYSPEED2 — один аргумент команды $CAC.
LEGEND = rb'It comes from "aka dama(red ball)"\nin some legend.'


def digest(data):
    return hashlib.sha256(data).digest()


def input_pair(path, companion=None):
    """Require one local BIN referenced by one single-track CUE."""
    ext = path.suffix.lower()
    if ext not in ('.bin', '.cue'):
        raise ValueError('Для установки нужна пара файлов .bin и .cue американской версии.')
    if ext=='.bin':
        binary, cue = path, companion or path.with_suffix('.cue')
    else:
        binary, cue = companion, path
    if cue.suffix.lower()!='.cue' or (binary and binary.suffix.lower()!='.bin'):
        raise ValueError('Укажите один BIN и один CUE.')
    if not cue.is_file():
        raise ValueError(f'Не найден CUE: {cue}')
    if cue.stat().st_size>65536:
        raise ValueError('Слишком большой файл CUE.')
    raw = cue.read_bytes()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp1251')
    lines = [line.strip() for line in text.splitlines() if line.strip()
             and not re.match(r'\s*REM(?:\s|$)', line, re.I)]
    if (len(lines)!=3 or ' '.join(lines[1].upper().split())!='TRACK 01 MODE2/2352'
            or ' '.join(lines[2].upper().split())!='INDEX 01 00:00:00'):
        raise ValueError('Нужен CUE с одной дорожкой TRACK 01 MODE2/2352 и INDEX 01 00:00:00.')
    match = re.fullmatch(r'FILE\s+(?:"([^"]+)"|([^\s"]+))\s+BINARY', lines[0], re.I)
    if not match:
        raise ValueError('В CUE ожидается строка FILE "имя.bin" BINARY.')
    name = match[1] or match[2]
    if any(c in name for c in '/\\:\0') or Path(name).suffix.lower()!='.bin':
        raise ValueError('В FILE укажите имя BIN без пути, в одной папке с CUE.')
    referenced = cue.with_name(name)
    if binary is not None and binary.absolute()!=referenced.absolute():
        raise ValueError(f'CUE ссылается на {name}, а выбран {binary.name}. Проверьте FILE.')
    if not referenced.is_file():
        raise ValueError(f'Не найден BIN из CUE: {referenced}')
    return referenced, cue


def source(path, companion=None):
    path, _ = input_pair(path, companion)
    if path.stat().st_size != CONFIG['size']:
        raise ValueError('Неверный размер BIN. Нужен исходный американский CD, 2352 байта на сектор.')
    data = bytearray(CONFIG['size'])
    with path.open('rb') as stream:
        if stream.readinto(data) != len(data) or stream.read(1):
            raise ValueError('Размер образа изменился при чтении.')
    if digest(data).hex() != CONFIG['sha256']:
        raise ValueError('SHA-256 файла BIN не совпадает.')
    return data


def rows(filename):
    seen = set()
    for no, line in enumerate((SOURCES/filename).read_text('utf8').splitlines()[1:], 2):
        offsets, n, s = line.split('\t')
        if not s or int(n) < 1 or re.search(r'%(?![sd]|[.])', s):
            raise ValueError(f'{filename}:{no}')
        for offset in offsets.split(','):
            i = int(offset, 16)
            if i in seen:
                raise ValueError(f'Повтор {offset}')
            seen.add(i)
            yield i, int(n), s


def interface(elf):
    moved = ps2_text.prepare_card_labels(elf)
    moved.update(ps2_text.prepare_sword_labels(elf))
    count = 0
    for i, n, text in rows('interface.tsv'):
        # В исходной таблице остаются адреса английских строк для review.py.
        i = moved.get(i, i)
        end = elf.index(0,i)
        orig = bytes(elf[i:end])
        linebreak = '\r\n' if b'\r\n' in orig else '\n'
        new = encode(text.replace(r'\n',linebreak))
        codes = [t for t in tokens(orig) if t != b'\x81\x98']
        if (not (0x118388 <= i <= 0x122898) or not orig or elf[i-1] or end>i+n or any(elf[end:i+n+1]) or
                len(new)>n or tokens(new)!=codes):
            raise ValueError(f'SLUS {i:x} ({n}): {text}')
        elf[i:i+n] = new.ljust(n,b'\0')
        count += 1
    return count


def fit_dialogue(orig, text, size, offset):
    """Сохраняем строки, включая разрывы на границах составных реплик."""
    lines = text.split(r'\n')
    source_lines = orig.split(b'\\n')
    if [bool(s.strip()) for s in lines] != [bool(s.strip()) for s in source_lines]:
        raise ValueError(f'VOLUME {offset:x}: проверь число строк и пустые строки')
    if len(lines)>1 and (any(re.fullmatch('[А-ЯЁа-яё]', s.strip()) for s in lines)
                         or any(re.search(' [А-ЯЁа-яё]$', s.rstrip()) for s in lines[:-1])):
        raise ValueError(f'VOLUME {offset:x}: одиночная буква у переноса')
    encoded = [encode(line) for line in lines]
    extra = size-sum(map(len,encoded))-2*(len(lines)-1)
    if extra<0:
        raise ValueError(f'VOLUME {offset:x}: превышение на {-extra} байт')
    # Длина подставляемых имён неизвестна. Сохраняем для них прежнее заполнение.
    if (len(lines)==1 or '%s' in text or '%d' in text or
            (lines[-1] and len(encoded[-1])+extra<=max(map(len,source_lines)))):
        return b'\\n'.join(encoded).ljust(size)
    # Если пробелы растянут последнюю строку за пределы оригинала,
    # распределяем их по концам коротких строк, сохраняя размер поля.
    widths = list(map(len, encoded))
    visible = [i for i, line in enumerate(lines) if line.strip()]
    if not visible:
        raise ValueError(f'VOLUME {offset:x}: пустая реплика')
    for _ in range(extra):
        i = min(visible, key=widths.__getitem__)
        widths[i] += 1
    return b'\\n'.join(line.ljust(width) for line,width in zip(encoded,widths))


def choice_offsets(volume, start=0x5ca9000, end=0x6402000):
    """Адреса вариантов ответа в командах SEL и $CAE оригинального сценария."""
    command = re.compile(rb'(?<![A-Za-z0-9_])(?:SEL|\$CAE)\s+(?:[^";\0]|"[^"\0]*")*;')
    quoted = re.compile(rb'"(?:@\d{3})?([^"\0]*)"')
    return {field.start(1)
            for match in command.finditer(volume, start, end)
            for field in quoted.finditer(volume, match.start(), match.end())}


def position_tutorial_bubbles(volume):
    # У этих двух реплик при X=340 и X=300 за экран уходит правая рамка.
    # Меняем только X, сохраняя размеры команд, Y и время показа.
    for offset, old, new in ((0x5ccbbc6, 340, 270), (0x5ccbcec, 300, 258)):
        command = f'$CB0 #CHID_TEACHER,{old},50;$TeacherSay "'.encode('ascii')
        start = offset - len(command)
        if volume[start:offset] != command:
            raise ValueError(f'Не найдена позиция реплики {offset:x}')
        volume[start:offset] = command.replace(str(old).encode(), str(new).encode())


def scripts(volume):
    position_tutorial_bubbles(volume)
    count = 0
    choices = choice_offsets(volume)
    for i,n,text in rows('dialogue.tsv'):
        if i in choices:
            if re.search(r'(?<!\.)\.\s*$', text):
                raise ValueError(f'VOLUME {i:x}: лишняя точка в конце варианта ответа')
            choices.remove(i)
        orig = bytes(volume[i:i+n])
        new = fit_dialogue(orig, text, n, i)
        if not (0x5ca9000 <= i < 0x6402000 and
                (volume[i-1]==34 or re.fullmatch(rb'"@\d{3}',volume[i-5:i])) and
                volume[i+n]==34 and (b'"' not in orig or orig==LEGEND) and
                b'"' not in new and len(new)==n and
                b'\\' not in new.replace(b'\\n',b'') and tokens(orig)==tokens(new)
                and re.findall(rb'\d+', orig)==re.findall(rb'\d+', new)):
            raise ValueError(f'VOLUME {i:x} ({n}): {text} / {orig!r}')
        volume[i:i+n] = new
        count += 1
    if choices:
        raise ValueError(f'Пропущен вариант ответа по адресу {min(choices):x}')
    return count


def names(volume):
    start = 0x5ca8800
    end = start+1386
    orig = volume[start:end].splitlines()
    localized = (SOURCES/'names.txt').read_text('utf8').splitlines()
    pos = start
    for name, text in zip(orig,localized,strict=True):
        new = encode(text)
        if bool(name)!=bool(new) or len(new)>len(name):
            raise ValueError(text)
        volume[pos:pos+len(name)] = new.ljust(len(name))
        pos += len(name)+2
    if pos!=end:
        raise ValueError('namelist.txt')
    return sum(map(bool,orig))


def localize(image):
    elf = disc.extract(image,93632,1198768)
    volume = disc.extract(image,94218,132314355)
    stats = dict(interface=interface(elf), names=names(volume), dialogue=scripts(volume))
    ps2_text.install(elf)
    font.install(volume)
    stats["menu_labels"] = menu.install(volume)
    stats["skill_notes"] = moves.install(elf, dict(menu.resources(volume))['skill'])
    return {disc.ELF: elf, disc.VOLUME: volume}, stats


def build(image):
    files, stats = localize(image)
    disc.patch(image, files)
    stats.update(sectors=len(image)//disc.RAW, result_sha256=digest(image).hex())
    return image, stats


def install(original, output, development=False, *, companion=None):
    if output.suffix.lower()!='.bin':
        raise ValueError('Для результата укажите файл с расширением .bin.')
    cue = output.with_suffix('.cue')
    for path in (output, cue):
        if path.exists():
            raise FileExistsError(f'Файл уже существует: {path}')
    sheet = (f'FILE "{output.name}" BINARY\r\n'
             '  TRACK 01 MODE2/2352\r\n  INDEX 01 00:00:00\r\n').encode('utf8')
    print('Проверка исходной пары BIN и CUE...', flush=True)
    image = source(original, companion)
    print('Сборка русского CD...', flush=True)
    image, stats = build(image)
    if len(image)!=CONFIG['result_size']:
        raise ValueError('Размер BIN отличается от указанного в project.json.')
    expected = stats['result_sha256']
    if not development and expected != CONFIG['result_sha256']:
        raise ValueError('SHA-256 результата отличается от версии в project.json. '
                         'Для проверки своих правок используйте --development.')
    print('Запись и проверка результата...', flush=True)
    # Exclusive creation also prevents overwriting a file created during the build.
    created = []
    try:
        with output.open('x+b') as stream:
            created.append(output)
            stream.write(image)
            stream.seek(0)
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('Ошибка проверки записанного образа.')
        with cue.open('xb') as stream:
            created.append(cue)
            stream.write(sheet)
        if cue.read_bytes()!=sheet:
            raise ValueError('Ошибка проверки записанного CUE.')
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    return stats


def main():
    parser = argparse.ArgumentParser(description='Русификатор Way of the Samurai (USA) для PS2')
    parser.add_argument('--input', type=Path, nargs='+', required=True,
                        help='CUE, BIN или оба файла в любом порядке')
    parser.add_argument('--output', type=Path, help='По умолчанию рядом с оригиналом с окончанием .ru.bin')
    parser.add_argument('--development', action='store_true', help='Разрешить изменения перевода относительно выпуска')
    args = parser.parse_args()
    if len(args.input)>2:
        parser.error('Укажите только одну пару BIN и CUE.')
    original = args.input[0]
    companion = args.input[1] if len(args.input)==2 else None
    output = args.output or original.with_suffix('.ru.bin')
    try:
        stats = install(original, output, args.development, companion=companion)
    except (OSError, ValueError) as error:
        sys.exit(f'Ошибка: {error}')
    print('SHA-256:', stats['result_sha256'])
    print('Готово:', output, 'и', output.with_suffix('.cue'))


if __name__ == '__main__':
    main()
