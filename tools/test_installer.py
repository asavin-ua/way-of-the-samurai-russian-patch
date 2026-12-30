"""Exercise the Python installer and, on Windows, the drag-and-drop launcher."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import build
import menu
import ps2_text
from codec_ru import ALPHABET
import verify


def test_dialogue_layout():
    # Одинакового числа строк недостаточно, если на одной строке осталась буква.
    original = rb'Learning to use\nbasic controls.'
    for bad in (r'Я\nОБЪЯСНЮ.', r'НАЧНЁМ С\nОСНОВ.', r'\nНАЧНЁМ.', 'НАЧНЁМ.'):
        try:
            build.fit_dialogue(original, bad, len(original), 0)
        except ValueError:
            continue
        raise AssertionError(bad)
    text = r'НАЧНЁМ\nС ОСНОВ.'
    data = build.fit_dialogue(original, text, len(original), 0)
    parts = data.split(b'\\n')
    if (len(data)!=len(original) or max(map(len,parts))-min(map(len,parts))>1
            or [s.rstrip() for s in parts]!=build.encode(text).split(b'\\n')):
        raise AssertionError('Ошибочное заполнение строк')
    for orig, ru in [(rb'\nfrom a legend.',r'\nИЗ ЛЕГЕНДЫ.'), (rb'... Thanks,\n',r'...СПАСИБО,\n')]:
        data = build.fit_dialogue(orig, ru, len(orig), 0)
        if len(data)!=len(orig) or data.split(b'\\n').index(b'')!=orig.split(b'\\n').index(b''):
            raise AssertionError('Утерян перенос составной реплики')


def test_button_names():
    for name, code in [('START', b'START'), ('SELECT', b'SELECT')]:
        if build.encode(name)!=code or build.tokens(code)!=[name.encode('ascii')]:
            raise AssertionError(f'Неверная кодировка кнопки {name}')
    letters = build.encode(''.join(ALPHABET))
    if (len(set(letters))!=66 or max(letters)>=128 or set(letters) & set(b'\0\t\n\r ')
            or build.tokens(build.encode('СТАРТ'))):
        raise AssertionError('Пересечение кодов букв и команд')
    if build.tokens(b'Start')!=[b'START'] or build.tokens(b'Select Sword'):
        raise AssertionError('Неверное распознавание названия кнопки')
    if build.tokens(build.encode('НАЖМИ START, SELECT, R1, L1'))!=[b'START',b'SELECT',b'R1',b'L1']:
        raise AssertionError('Нарушен порядок кнопок')


def test_keyboard_and_sim():
    keys = ps2_text.keyboard_bytes()
    if len(keys) != 90 or build.encode('АаЁёЯя') == build.encode('ААЁЁЯЯ'):
        raise AssertionError('Потерян регистр букв клавиатуры')
    for name in ('Андрей', 'Алёна', 'Ёж', 'Кэндзи', 'ШщЪъЫыЬьЭэЮюЯя', 'ЯША-7', 'А Б', 'ЩЪЫЬЭЮЯ'):
        typed = bytes(keys[keys.index(ALPHABET.get(ch, ord(ch)))] for ch in name)
        if typed != build.encode(name):
            raise AssertionError(name)
    # Литералы, перекрывающиеся ссылки и переход через край окна.
    for raw in (b'ABC', b'ABC'*18, bytes(range(256))*20, bytes(8192)):
        packed = menu.compress_sim(raw)
        if menu.decompress_sim(packed + bytes(12)) != raw:
            raise AssertionError('Ошибка упаковки SIM')


def test_choices():
    script = (b'#all SEL #CHID_TEACHER,"Like this?";#all SEL 0,"No.";'
              b'$CAE 0,"Yes.","No.","...";$CAC 16,5,"@261No.",2.0,1,1;')
    offsets = sorted(build.choice_offsets(script, 0, len(script)))
    if [script[i:script.index(b'"',i)] for i in offsets]!=[b'Like this?',b'No.',b'Yes.',b'No.',b'...']:
        raise AssertionError('Нарушено распознавание вариантов ответа')
    lines = {i:text for i,n,text in build.rows('dialogue.tsv')}
    for i, expected in [(0x5ccb356, r'Привет,\n%s!'), (0x5ccb45d, '<<Как говорить>>'),
                        (0x5ccb838,'Вот так?'), (0x5ccb85c,'Нет'), (0x5ccc455,'Да'),
                        (0x5ccc473,'Нет'), (0x63b706c,'Да.')]:
        if lines[i]!=expected:
            raise AssertionError(f'Пунктуация в строке {i:x}')


def test_dialogue_context():
    lines = {i: text for i, _, text in build.rows('dialogue.tsv')}
    # Один английский вопрос в усадьбе адресован двум разным персонажам.
    murasaki = (0x5cdb222, 0x5cdb3ab, 0x5cdb506, 0x5cdb634)
    tesshin = (0x5cdb280, 0x5cdb2f6, 0x5cdb76a, 0x5cdb7e0, 0x5cdb9eb, 0x5cdbbb0, 0x5cdbc26)
    for addresses, expected in (
        (murasaki, 'Вы здесь главная?'),
        (tesshin, 'Ты главный?'),
        ((0x5cb654b, 0x5cb6918, 0x5cb6a6f), 'Ты не ранена?'),
        ((0x5cb6572, 0x5cb693f), 'Ты в порядке?'),
        ((0x5cdf9c1,), r'Я давно ждала\nтакого, как ты.'),
        ((0x5d1cd63,), '...Ты милая'),
        ((0x5f0fb5a,), 'Останови его сама'),
        ((0x6091753,), r'Я не сдался.\nЭто ещё не конец!'),
        ((0x60941f4,), r'Хм!\nЯ так и знала!'),
    ):
        for address in addresses:
            if lines[address] != expected:
                raise AssertionError(f'Проверьте род и адресата реплики {address:x}')


def test(original):
    test_button_names()
    test_keyboard_and_sim()
    test_choices()
    test_dialogue_context()
    test_dialogue_layout()
    binary, cue = build.input_pair(original)
    with tempfile.TemporaryDirectory(dir=build.ROOT) as folder:
        root = Path(folder)
        clean = root/binary.name
        sheet = root/cue.name
        output = clean.with_suffix('.ru.bin')
        shutil.copyfile(binary, clean)
        shutil.copyfile(cue, sheet)
        kit = root/'Русификатор'
        kit.mkdir()
        for filename in ('install.cmd','project.json'):
            shutil.copyfile(build.ROOT/filename,kit/filename)
        for name in ('sources','tools'):
            shutil.copytree(build.ROOT/name,kit/name)

        def run(command, code):
            proc = subprocess.run(command, cwd=root, input=b'\r\n', stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=180)
            if proc.returncode != code:
                raise RuntimeError(proc.stdout.decode('utf8', 'replace'))

        cli = [sys.executable, '-B', kit/'tools/build.py', '--input']
        launcher = [kit/'install.cmd'] if os.name=='nt' else cli
        # Run outside the copied installer, with both inputs relative to cwd.
        run([*launcher, clean.name, sheet.name], 0)
        if sheet.read_bytes()!=cue.read_bytes():
            raise RuntimeError('Изменён исходный CUE')
        verify.verify(sheet, output)
        with output.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != build.CONFIG['result_sha256']:
                raise ValueError('Контрольная сумма результата не совпадает с project.json')
        run([*cli, clean, '--output', output], 1)
        reject = ['--output', root/'rejected.bin']
        run([*cli, sheet, '--output', root/'invalid.iso'], 1)
        for ext in ('.cue', '.bin'):
            existing = root/('rejected'+ext)
            existing.write_bytes(b'keep')
            run([*cli, sheet, *reject], 1)
            if existing.read_bytes()!=b'keep':
                raise AssertionError('Перезаписан файл результата')
            existing.unlink()
        custom = root/'Перевод (CD).bin'
        run([*launcher, sheet.name, clean.name, custom.name] if os.name=='nt'
            else [*cli, sheet, '--output', custom], 0)
        if build.input_pair(custom.with_suffix('.cue'))[0]!=custom:
            raise AssertionError('Неверная ссылка в CUE')
        custom.unlink()
        custom.with_suffix('.cue').unlink()
        run([*cli, output, *reject], 1)
        run([*cli, sheet, sheet, *reject], 1)
        run([*cli, sheet, root/'another.bin', *reject], 1)
        sheet.unlink()
        run([*cli, clean, *reject], 1)
        for invalid in ('TRACK 01 MODE1/2048\nINDEX 01 00:00:00',
                        'TRACK 01 MODE2/2352\nINDEX 01 00:02:00',
                        'TRACK 01 MODE2/2352\nINDEX 01 00:00:00\nTRACK 02 AUDIO'):
            sheet.write_text(f'FILE "{clean.name}" BINARY\n{invalid}\n', encoding='utf8')
            run([*cli, sheet, *reject], 1)
        shutil.copyfile(cue, sheet)
        with clean.open('r+b') as stream:
            first = stream.read(1)
            stream.seek(0)
            stream.write(bytes([first[0]^1]))
        run([*cli, sheet, '--output', root/'wrong-hash.bin'], 1)
        with clean.open('r+b') as stream:
            stream.write(first)
        clean.write_bytes(b'wrong size')
        run([*cli, sheet, '--output', root/'wrong-size.bin'], 1)
        clean.unlink()
        run([*cli, sheet, *reject], 1)
        if set(root.iterdir()) != {sheet, output, output.with_suffix('.cue'), kit}:
            raise RuntimeError('Лишние файлы после установки')
        print('OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    args = parser.parse_args()
    test(args.input.resolve())
