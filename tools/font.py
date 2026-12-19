"""Compile two Cyrillic glyph sets into Samurai.pim using the stock FNT metrics."""
from pathlib import Path
import struct
from codec_ru import CUSTOM, SHARED, UPPER, QUOTES

FNT = 0x2f69800
PIM = 0x2f6b800 + 96
ROOT = Path(__file__).resolve().parents[1]
GLYPHS = ROOT / 'sources/glyphs.tsv'


# Ширина ячеек в пикселях, без двухпиксельного интервала движка.
WIDTHS = dict(zip("БГДЁЖЗИЙЛПУФЦЧШЩЪЫЬЭЮЯ"
                  "бвгдёжзийклмнптфцчшщъыьэюя",
                  [9,7,10,7,10,8,10,10,10,9,9,10,10,9,10,10,10,10,8,9,10,9,
                   8,7,7,9,8,10,7,8,8,8,8,10,8,8,8,10,9,8,10,10,9,10,7,8,10,8],
                  strict=True))
WIDE = 0x8440


def pointers(volume):
    count, = struct.unpack_from('<I', volume, FNT+12)
    for i in range(count):
        lo, hi, offset = struct.unpack_from('<HHI', volume, FNT+52+8*i)
        for code in range(lo, hi+1):
            ptr, = struct.unpack_from('<I', volume, FNT+offset+(code-lo)*4)
            if ptr:
                yield code, ptr


def layout():
    for char, code in CUSTOM.items():
        yield char, 0, code, WIDTHS[char], 22 if char == 'ф' else 20
        if char.isupper():
            yield char, 1, WIDE+UPPER.index(char), min(21, WIDTHS[char]+9), 20
    for char, code in QUOTES.items():
        yield char, 1, int.from_bytes(code, 'big'), 19, 20


def separate_alphabets(volume):
    # В английском издании освобождаем блок хираганы. Его 83 указателя
    # дают 32 дополнительных однобайтных кода и 51 место в широком наборе.
    slots = dict(pointers(volume))
    free = [slots.pop(code) for code in range(0x829f, 0x82f2)]
    # Две полосы внутри старого блока, высотой 22 и 21 пиксель.
    x, y = 0, 177
    for char, latin in SHARED.items():
        if char.isupper():
            slots[WIDE+UPPER.index(char)] = slots[0x8260+latin-ord('A')]
    metrics = sorted(layout(), key=lambda item: -item[-1])
    for i, (char, wide, code, w, h) in enumerate(metrics):
        if x+w>512:
            x, y = 0, y+22
        if y+h>220:
            raise ValueError(f'Буква {char} выходит за отведённую область')
        ptr = free[i]
        struct.pack_into('<HHHBB', volume, FNT+ptr, x, y, 0, w, h)
        slots[code] = ptr
        x += w

    ranges = [(1, 127), (0x8140, 0x81e7), (0x824f, 0x8258),
              (0x8260, 0x8279), (0x8281, 0x829a), (0x8340, 0x8396),
              (0x83c0, 0x83d6), (WIDE, WIDE+50), (0x8740, 0x8799)]
    offset = 0xc4
    for i, (lo, hi) in enumerate(ranges):
        struct.pack_into('<HHI', volume, FNT+52+8*i, lo, hi, offset)
        for code in range(lo, hi+1):
            struct.pack_into('<I', volume, FNT+offset, slots.get(code, 0))
            offset += 4
    if offset != 0xa44:
        raise ValueError('Изменился размер таблицы указателей шрифта')


def cells(volume):
    slots = dict(pointers(volume))
    for char, wide, code, _, _ in layout():
        yield char, wide, *struct.unpack_from('<HHxxBB', volume, FNT+slots[code])


def install(volume):
    separate_alphabets(volume)
    lines = GLYPHS.read_text('utf8').splitlines()
    for (char, wide, x, y, w, h), line in zip(cells(volume), lines, strict=True):
        key, data = line.split('\t')
        if key != char+str(int(wide)) or len(data) != w*h:
            raise ValueError(key)
        for j, value in enumerate(data):
            px = x+j%w
            i = PIM + (y+j//w)*256 + px//2
            shift = 4*(px%2)
            volume[i] = (volume[i] & ~(15 << shift)) | (int(value) << shift)


def narrow_glyph(img, width, height):
    """Мягкий изгиб штрихов и скошенные окончания в стиле Samurai.fnt."""
    from PIL import Image
    scale = 8
    src = img.resize((width*scale, height*scale), Image.Resampling.LANCZOS)
    mesh = []

    def edge(t):
        frac = t/height - 0.5
        tip = max(0, 1-min(t, height-t)/2.8)
        dx = 0.48*frac
        inset = 0.68-0.46*tip
        rise = tip*0.75
        return (scale*(inset+dx),scale*(t-rise),scale*(width-inset+dx),scale*(t+rise))

    for y in range(height):
        a,b,c,d = edge(y)
        e,f,g,h = edge(y+1)
        mesh.append(((0, y*scale, width*scale, (y+1)*scale), (a,b,e,f,g,h,c,d)))
    curved = src.transform(src.size, Image.Transform.MESH, mesh, Image.Resampling.BILINEAR)
    return curved.resize((width, height), Image.Resampling.LANCZOS)


def rasterize(volume, path):
    # Optional developer tool only. The release uses the checked-in glyphs.
    from PIL import ImageFont, Image
    font = ImageFont.truetype(path, 96)
    lines = []
    for char, wide, code, w, h in layout():
        mask = font.getmask(char, mode='L')
        img = Image.frombytes('L', mask.size, bytes(mask))
        # У Samurai.fnt общая базовая линия. Основная часть строчной
        # буквы занимает девять пикселей, прописной — двенадцать.
        top = 5 if char.isupper() else 8
        if char in 'ЁЙбфёй':
            top = 1 if char.isupper() else 3
        bottom = 17 + (2 if char in 'ДЦЩдцщ' else 4 if char == 'ф' else 0)
        ink = img.crop(img.getbbox())
        if wide:
            width = 15 if char in QUOTES else w-1
            glyph = ink.resize((width,bottom-top),Image.Resampling.LANCZOS)
        else:
            glyph = narrow_glyph(ink, w, bottom-top)
        cell = Image.new('L',(w,h))
        cell.paste(glyph,(3 if char == '»' else 0,top))
        bias = 23 if wide else 18
        data = ''.join(str(min(3,(val+bias)//75)) for val in cell.tobytes())
        lines.append(char+str(int(wide))+'\t'+data)
    GLYPHS.write_text('\n'.join(lines)+'\n','utf8')
