"""Build menu labels in PIM files. No external libraries are needed to install."""
from dataclasses import dataclass
from pathlib import Path
import base64
import hashlib
import struct
import zlib

SOURCES = Path(__file__).resolve().parents[1] / 'sources'
LABELS = SOURCES / 'menu.tsv'
MASKS = SOURCES / 'menu_rasters.txt'


@dataclass(frozen=True)
class Label:
    asset: str
    x: int
    y: int
    w: int
    h: int
    clut: int
    bg: int
    fg: int
    face: str
    width: int
    height: int
    align: str
    text: str


def labels():
    for line in LABELS.read_text('utf8').splitlines()[1:]:
        fields = line.split('\t')
        label = Label(fields[0], *map(int,fields[1:8]), fields[8],
                      *map(int,fields[9:11]), *fields[11:])
        if (not 0 < label.width <= label.w or not 0 < label.height <= label.h
                or label.align not in ('left','center') or not label.text):
            raise ValueError(line)
        yield label


def signature():
    return hashlib.sha256(LABELS.read_text('utf8').encode()).hexdigest()


def resources(volume):
    _,_,count,base,_ = struct.unpack_from('>5I',volume)
    for i in range(count):
        _,pos,size,_,name,n = struct.unpack_from('>6I',volume,20+24*i)
        path = volume[base+name:base+name+n-1].decode('cp932')
        if path == r'menu\katana.sim':
            yield 'katana_sim', memoryview(volume)[base+pos:base+pos+size]
        elif path in (r'ui\UI.pim', r'ui\UI.TCD'):
            key = 'ui_tcd' if path.endswith('.TCD') else 'ui'
            yield key, memoryview(volume)[base+pos:base+pos+size]
        elif path in (r'ui\menu\menu_key.pim', r'ui\menu\menu_buki.pim',
                      r'ui\menu\menu_map.pim', r'ui\menu\menu_buki.tcd', r'ui\menu\skill.lst'):
            key = path[len('ui\\menu\\'):-4] + ('_tcd' if path.endswith('.tcd') else '')
            yield key, memoryview(volume)[base+pos:base+pos+size]
        elif path.startswith('menu\\') and path.endswith('.pim'):
            yield path[5:-4], memoryview(volume)[base+pos:base+pos+size]
        elif path == r'ui\vs\vs.pim':
            yield 'ui_vs', memoryview(volume)[base+pos:base+pos+size]
        elif path.startswith('ui\\ending\\') and path.endswith('.pim'):
            yield path[10:-4], memoryview(volume)[base+pos:base+pos+size]


class Page:
    """Текстуры GS PSMT4 и PSMT8 в 32-битном буфере передачи."""
    def __init__(self, data, *, first_layer=False):
        self.data = data
        size, self.offset = struct.unpack_from('<II', data, 20)
        k = self.offset - 48
        if k not in (0,48):
            raise ValueError('Неверный размер заголовка PIM')
        if first_layer:
            k = 0
        if data[k+2] not in (19,20):
            raise ValueError('Ожидается слой PSMT4 или PSMT8')
        self.indexed8 = data[k+2] == 19
        self.mask = 255 if self.indexed8 else 15
        self.width = 1 << data[k+8]
        self.stride, = struct.unpack_from('<H', data, 16)
        block, = struct.unpack_from('<H', data, k+42)
        self.pages = block // 32
        self.end = self.offset + size
        self.colors, self.palette = struct.unpack_from('<II',data,k+32)
        if block%32 or self.stride%64 or self.palette < self.end:
            raise ValueError('Неверное смещение PIM')

    def address(self, x, y):
        # В PSMT8 страница 128×64 и блок 16×16, в PSMT4 — 128×128 и 32×16.
        height = 64 if self.indexed8 else 128
        page = self.pages + (y//height)*(self.width//128) + x//128
        bx,by = (x//16%8,y//16%4) if self.indexed8 else (y//16%8,x//32%4)
        col = (page % (self.stride//64))*64 + bx*8
        col += (x&7) ^ (((y>>1 ^ y>>2)&1)*4)
        row = (page // (self.stride//64))*32 + by*8 + ((y>>2)&3)*2 + (y&1)
        byte = (y&2)//2 + (x//8%2)*2 if self.indexed8 else (x>>3)&3
        address = self.offset + (row*self.stride+col)*4 + byte
        if not (0 <= x < self.width and y >= 0 and self.offset <= address < self.end):
            raise ValueError(f'За границей PIM: {x}, {y}')
        return address, 0 if self.indexed8 else (y&2)*2

    def pixel(self, x, y):
        i,shift = self.address(x,y)
        return (self.data[i] >> shift) & self.mask

    def put(self, x, y, color):
        i,shift = self.address(x,y)
        self.data[i] = (self.data[i] & ~(self.mask << shift)) | (color << shift)

    def palette_colors(self, label=None):
        clut = label.clut if label is not None else 0
        size = (self.mask+1)*4
        start = self.palette + clut*size
        if not 0 <= clut < self.colors//256 or start+size > len(self.data):
            raise ValueError(f'Недоступна палитра {clut}')
        colors = [tuple(self.data[i:i+4]) for i in range(start,start+size,4)]
        if self.indexed8:
            # CLUT CSM1 меняет местами биты 3 и 4 индекса.
            colors = [colors[(i&~24) | ((i&8)<<1) | ((i&16)>>1)] for i in range(256)]
        return colors

    def ramp(self, label, background=None):
        colors = self.palette_colors(label)
        background = label.bg if background is None else background
        bg,fg = colors[background],colors[label.fg]
        if label.asset=='main':
            # В исходной строке START используются только эти пять индексов.
            return [0]*2 + [14]*4 + [12]*4 + [15]*3 + [13]*3
        if label.face == 'duel':
            # Первые пять уровней образуют чёрную обводку, остальные — золото.
            return [background] + sorted((i for i in range(16) if i!=background),
                                         key=lambda i: (colors[i][3], colors[i][1]))
        def distance(i, level):
            if label.face == 'epilogue' and label.asset.startswith('D_') and i >= 7:
                return float('inf')  # Вторая половина палитры отведена под тень.
            channels = (3,) if bg[3]==0 else range(4)
            return sum((15*colors[i][k] - ((15-level)*bg[k]+level*fg[k]))**2
                       for k in channels)
        return [background]+[min(range(len(colors)),key=lambda i:distance(i,t)) for t in range(1,15)]+[label.fg]

    def restore_portrait(self, label):
        """Восстановить полутона под светлыми буквами на финальном портрете."""
        gray = [color[1] for color in self.palette_colors(label)]
        nearest = [min(range(256),key=lambda i:abs(gray[i]-level)) for level in range(256)]
        x0,y0 = label.x,label.y
        x1,y1 = x0+label.w,y0+label.h
        # Левый край английской строки. Русские реплики местами длиннее,
        # под их началом оставляем нетронутыми блики на лицах.
        start = {325:301,346:363,367:363,335:262,356:355,
                 300:267,321:348,342:347,363:347}.get(y0,440 if x0==403 else x0)
        # Вместе с буквами убираем отдельные засечки и кайму шириной в пиксель.
        holes = {(x+dx,y+dy) for y in range(y0,y1) for x in range(start,x1)
                 if gray[self.pixel(x,y)]>94 for dx in (-1,0,1) for dy in (-1,0,1)
                 if x0<=x+dx<x1 and y0<=y+dy<y1}
        while holes:
            edge = {}
            for x,y in holes:
                neighbors = [gray[self.pixel(i,j)] for i,j in
                             ((x-1,y),(x+1,y),(x,y-1),(x,y+1)) if (i,j) not in holes]
                if neighbors:
                    edge[x,y] = nearest[round(sum(neighbors)/len(neighbors))]
            for (x,y),color in edge.items():
                self.put(x,y,color)
            holes.difference_update(edge)
        return [tuple(nearest[round((value*(15-t)+gray[label.fg]*t)/15)]
                      for t in range(15)) + (label.fg,) for value in gray]

    def write(self, label, raster):
        ramp = self.ramp(label)
        ramps = {}
        # У карты два оттенка бумаги. На свободных пикселях сохраняем
        # светлую фактуру, тёмные следы прежних букв заменяем фоном плашки.
        paper = {194: (192,193,194,196,198,204,209,211,215),
                 183: (165,183,238,240,250,252)}.get(label.bg, ()) if self.indexed8 else ()
        if len(raster)!=label.width*label.height:
            raise ValueError(label.text)
        portrait = self.restore_portrait(label) if label.asset.startswith('ED_') else None
        shadow = None
        if label.face=='epilogue' and label.asset.startswith('D_'):
            # Эпилог D идёт на светлом фоне. Здесь есть своя шкала для тени.
            colors = self.palette_colors(label)
            shadow = [0]+[min(range(7,16),key=lambda i:abs(colors[i][3]-128*t/15))
                          for t in range(1,16)]
        left = (label.w-label.width)//2 if label.align=='center' else 1
        top = (label.h-label.height)//2
        # Оба слова выровнены по верху. Два нижних ряда занимает хвост Ц.
        if label.asset in ('ui', 'gameover'):
            top = 0
        for j in range(label.h):
            for i in range(label.w):
                x,y = i-left,j-top
                level = 0
                if 0 <= x < label.width and 0 <= y < label.height:
                    level = int(raster[y*label.width+x],16)
                if shadow and not level and x>=2 and y>=2:
                    shade = int(raster[(y-2)*label.width+x-2],16)
                    self.put(label.x+i,label.y+j,shadow[shade])
                    continue
                if level == 0 and paper and self.pixel(label.x+i,label.y+j) in paper:
                    continue
                if portrait:
                    if not level:
                        continue
                    ramp = portrait[self.pixel(label.x+i,label.y+j)]
                if label.asset=='vsmenu' and label.x==883 and not level:
                    self.put(label.x+i,label.y+j,self.pixel(label.x+i,100))
                    continue
                if label.asset == 'gameover':
                    # Здесь слова впечатаны в рисунок. Продолжаем наклонные
                    # контуры самурая и меча из ближайшей строки вне букв.
                    px, py = label.x+i, label.y+j
                    row = 184 if py <= 191 else 198
                    dx = round((row-py) * (1 if px < 280 else 1.6))
                    bg = self.pixel(px+dx, row)
                    if bg not in ramps:
                        ramps[bg] = self.ramp(label, bg)
                    ramp = ramps[bg]
                self.put(label.x+i,label.y+j,ramp[level])


def clear_rank_background(data):
    """Убрать английские подписи, видимые до появления слоя со статистикой."""
    page = Page(data, first_layer=True)
    if not page.indexed8 or page.width!=1024 or page.pages!=0 or page.offset!=96:
        raise ValueError('Не найден фон экрана итогов в rank.pim')
    # Индексы однотонной заливки. Верхний левый угол Samurai граничит с дугой.
    for left,top,right,bottom,color in (
            (65,34,134,37,189), (64,37,134,47,189), (72,50,126,64,189),  # Samurai Index
            (320,44,393,63,220),  # Total
            (96,125,162,145,189),  # Title
            (233,183,472,199,189)):  # Number of People You Killed
        for y in range(top,bottom):
            for x in range(left,right):
                page.put(x,y,color)


def install(volume):
    lines = MASKS.read_text('ascii').splitlines()
    if lines[0] != signature():
        raise ValueError('После изменения menu.tsv выполните python -B tools/menu.py')
    assets = dict(resources(volume))
    clear_rank_background(assets['rank'])
    # Два слова на экране гибели имеют разные прозрачные цвета.
    if struct.unpack_from('<10H', assets['ui_tcd'], 50) != (
            177,109,75,13,0x107, 177,95,76,14,0x108):
        raise ValueError('Не найдены обе части GAME OVER в UI.TCD')
    # Дескриптор 20 задаёт прямоугольник Life. Справа и снизу свободное место.
    tcd = assets['menu_buki_tcd']
    if struct.unpack_from('<5H', tcd, 200) != (434,52,27,13,20):
        raise ValueError('Не найден исходный размер подписи Life')
    struct.pack_into('<HH', tcd, 204, 51, 16)
    sim = assets['katana_sim']
    if decompress_sim(sim) != assets['katana']:
        raise ValueError('Не совпали исходные текстуры выбора меча')
    pages = {}
    count = 0
    for label, raster in zip(labels(),lines[1:],strict=True):
        if label.asset not in pages:
            pages[label.asset] = Page(assets[label.asset])
        page = pages[label.asset]
        if label.asset=='chara' and label.y==308:
            # The decorative C crosses the frame. Continue each original border row.
            for row in (*range(304,308), *range(350,370)):
                for x in range(220,266):
                    page.put(x,row,page.pixel(205,row))
        if raster.startswith('z'):
            raster = zlib.decompress(base64.b64decode(raster[1:],validate=True)).decode('ascii')
        page.write(label,raster)
        if label.asset=='menu_key' and label.y==864:
            # Нижние штрихи английского заголовка доходили до двух рядов рамки.
            for y in (888,889):
                for x in range(24,232):
                    page.put(x,y,page.pixel(20+x%2,y))
        count += 1
    packed = compress_sim(assets['katana'])
    if len(packed) > len(sim):
        raise ValueError('Текстура выбора меча не помещается в katana.sim')
    sim[:] = packed.ljust(len(sim), b'\0')
    return count


def compress_sim(raw):
    """LZSS с окном 4096 байт и начальной позицией записи 4096 - 18."""
    data = bytes(raw)
    out = bytearray(8)
    i = 0
    while i < len(data):
        flag = len(out)
        out.append(0)
        for bit in range(8):
            if i == len(data):
                break
            # Конец поиска допускает копирование с перекрытием.
            start = max(0, i-4078)
            length = 2
            while length < min(18, len(data)-i):
                match = data.rfind(data[i:i+length+1], start, i+length)
                if match < 0:
                    break
                offset = (match-18) & 4095
                length += 1
            if length < 3:
                out[flag] |= 1 << bit
                out.append(data[i])
                i += 1
            else:
                out.extend((offset & 255, ((offset >> 4) & 240) | (length-3)))
                i += length
    struct.pack_into('<II', out, 0, len(out), len(data))
    return out


def decompress_sim(data):
    size, expected = struct.unpack_from('<II', data)
    if not 8 <= size <= len(data):
        raise ValueError('Неверная длина SIM')
    raw = bytearray()
    cursor = 8
    while cursor < size:
        flags = data[cursor]
        cursor += 1
        for bit in range(8):
            if cursor == size:
                break
            if flags & (1 << bit):
                raw.append(data[cursor])
                cursor += 1
            else:
                if cursor + 2 > size:
                    raise ValueError('Оборванная ссылка в SIM')
                lo, hi = data[cursor:cursor+2]
                cursor += 2
                offset = lo | ((hi & 0xf0) << 4)
                distance = ((len(raw) - 18 - offset) & 4095) or 4096
                for _ in range((hi & 15) + 3):
                    raw.append(raw[-distance] if len(raw) >= distance else 0)
    if len(raw) != expected:
        raise ValueError('Неверная длина распакованной текстуры')
    return raw


def button_mask(text, font):
    """Маска строки с кнопками. В Verdana нет символов ○ и △."""
    from PIL import Image, ImageDraw
    from re import split
    parts = split('([○×□△])', text)
    widths = [96 if i%2 else round(font.getlength(part)) for i,part in enumerate(parts)]
    mask = Image.new('L', (sum(widths)+8, 144))
    draw = ImageDraw.Draw(mask)
    x = 4
    for part,width in zip(parts,widths):
        if part=='○':
            draw.ellipse((x+6,20,x+90,104),outline=255,width=9)
        elif part=='×':
            draw.line((x+14,28,x+82,96),fill=255,width=10)
            draw.line((x+14,96,x+82,28),fill=255,width=10)
        elif part=='□':
            draw.rectangle((x+9,23,x+87,101),outline=255,width=9)
        elif part=='△':
            draw.polygon([(x+48,17),(x+95,101),(x+1,101)],outline=255,width=9)
        else:
            draw.text((x,97),part,font=font,fill=255,anchor='ls')
        x += width
    return mask


def epilogue_mask(label, font):
    """Общий кегль и левый край для всех строк одного слайда."""
    from PIL import Image, ImageDraw
    lines = label.text.split(r'\n')
    width = max(round(font.getlength(line)) for line in lines)
    if not width or len(lines)>10:
        raise ValueError(label.asset)
    step = min(144, (label.height-6)*4//len(lines))
    block = Image.new('L', (width+24,step*len(lines)+24))
    draw = ImageDraw.Draw(block)
    for j,line in enumerate(lines):
        draw.text((12,12+j*step+88),line,font=font,fill=255,anchor='ls')
    block = block.crop(block.getbbox())
    w,h = min(label.width-10,round(block.width/4)),round(block.height/4)
    if h > label.height-4 or w*4 < block.width*0.7:
        raise ValueError(f'Слишком плотный набор {label.asset}')
    mask = Image.new('L',(label.width,label.height))
    mask.paste(block.resize((w,h),Image.Resampling.BOX),((label.width-w)//2,(label.height-h)//2))
    return ''.join(format(round(15*(v/255)**0.85),'x') for v in mask.tobytes())


def duel_mask(label, font):
    from PIL import Image, ImageFilter
    glyphs = font.getmask(label.text,mode='L')
    ink = Image.frombytes('L',glyphs.size,bytes(glyphs)).crop(glyphs.getbbox())
    w,h = label.width,label.height
    mask = Image.new('L',(w,h))
    mask.paste(ink.resize((w-6,h-6),Image.Resampling.BOX),(3,3))
    border = mask.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(0.6))
    return ''.join(format(round((5*b+10*m)/255),'x')
                   for b,m in zip(border.tobytes(),mask.tobytes()))


def compile_labels():
    """Optional typesetting. Only the developer regenerating labels needs Pillow."""
    from PIL import ImageFont
    faces = {key:ImageFont.truetype(name,96) for key,name in
             [('sans','verdana.ttf'),('bold','verdanab.ttf'),('serif','georgiab.ttf'),
              ('candara','Candarab.ttf')]}
    out = [signature()]
    for label in labels():
        if label.face in ('epilogue','duel'):
            if label.face=='epilogue':
                raster = epilogue_mask(label,faces['candara'])
            else:
                raster = duel_mask(label,faces['serif'])
            out.append('z'+base64.b64encode(zlib.compress(raster.encode('ascii'),9)).decode('ascii'))
            continue
        if label.face=='buttons':
            glyphs = button_mask(label.text,faces['sans'])
            data = glyphs.tobytes()
        else:
            glyphs = faces[label.face].getmask(label.text,mode='L')
            data = bytes(glyphs)
        left,top,right,bottom = glyphs.getbbox()
        # Average font coverage inside each target texel before quantizing to 4 bits.
        stride = glyphs.size[0]
        chars = []
        for j in range(label.height):
            y1 = top+j*(bottom-top)//label.height
            y2 = top+(j+1)*(bottom-top)//label.height
            for i in range(label.width):
                x1 = left+i*(right-left)//label.width
                x2 = left+(i+1)*(right-left)//label.width
                total = sum(sum(data[y*stride+x1:y*stride+x2]) for y in range(y1,y2))
                coverage = total / ((x2-x1)*(y2-y1)*255)
                chars.append(format(round(15*coverage**0.85),'x'))
        out.append(''.join(chars))
    MASKS.write_text('\n'.join(out)+'\n','ascii')


if __name__=='__main__':
    compile_labels()
