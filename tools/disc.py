"""Чтение и обновление секторов американского CD-ROM XA."""
import struct

RAW, USER, START = 2352, 2048, 24
ELF = 'SLUS_204.07'
VOLUME = 'VOLUME.DAT'


def extract(image, lba, length):
    return bytearray(b''.join(image[i+START:i+START+USER]
                     for i in range(lba*RAW,(lba+(length+USER-1)//USER)*RAW,RAW))[:length])


def inventory(image):
    """Read both endian copies of each ISO extent, including nested directories."""
    total = len(image)//RAW
    files, visited = {}, set()

    def number(offset):
        value = struct.unpack_from('<I', image, offset)[0]
        if value != struct.unpack_from('>I', image, offset+4)[0]:
            raise ValueError('Расхождение копий ISO 9660')
        return value

    def visit(pos, path, directory):
        lba, length = number(pos+2), number(pos+10)
        if not length or lba*USER+length > total*USER or path in files:
            raise ValueError(f'Некорректная запись ISO {path}')
        if not directory:
            files[path] = lba, length
            return
        if lba in visited or len(visited)>=5 or length>USER:
            raise ValueError(f'Некорректный каталог ISO {path}')
        visited.add(lba)
        p = lba*RAW+START
        end = p+length
        while p<end and image[p]:
            if p+33>end or image[p]<33+image[p+32] or p+image[p]>end:
                raise ValueError(f'Повреждён каталог {path}')
            name = image[p+33:p+33+image[p+32]].decode('ascii').split(';')[0]
            if name not in ('\0','\1'):
                folder = bool(image[p+25]&2)
                visit(p, path+name+('/' if folder else ''), folder)
            p += image[p]

    pvd = 16*RAW+START
    if image[pvd:pvd+7]!=b'\x01CD001\x01' or number(pvd+80)!=total:
        raise ValueError('Неверный размер тома ISO 9660')
    visit(pvd+156, '', True)
    return files


def tables():
    edc, double, third = [], bytearray(256), bytearray(256)
    for i in range(256):
        value = i
        for _ in range(8):
            value = (value >> 1) ^ (0xd8018001 if value & 1 else 0)
        edc.append(value)
        double[i] = (i << 1) ^ (0x11d if i & 128 else 0)
        third[i ^ double[i]] = i
    return edc, double, third


EDC, DOUBLE, THIRD = tables()


def parity(data, rows, columns, step, increment):
    result = bytearray(2*rows)
    for row in range(rows):
        pos = (row//2)*step + row%2
        a = b = 0
        for _ in range(columns):
            value = data[pos]
            a = DOUBLE[a ^ value]
            b ^= value
            pos = (pos + increment) % len(data)
        a = THIRD[DOUBLE[a] ^ b]
        result[row] = a
        result[row+rows] = a ^ b
    return result


def checksum(sector):
    """Mode 2 Form 1. ECC считает адрес и режим нулевыми, Q включает P."""
    if sector[15]!=2 or sector[18]&0x20 or sector[16:20]!=sector[20:24]:
        raise ValueError('Ожидался сектор Mode 2 Form 1')
    crc = 0
    for value in sector[16:2072]:
        crc = (crc >> 8) ^ EDC[(crc ^ value) & 255]
    data = bytearray(4)
    data.extend(sector[16:2072])
    data.extend(struct.pack('<I', crc))
    data.extend(parity(data, 86, 24, 2, 86))
    data.extend(parity(data, 52, 43, 86, 88))
    return data[2060:]


def patch(image, files):
    items = inventory(image)
    for name, data in files.items():
        lba, size = items[name]
        if size != len(data):
            raise ValueError(f'Изменился размер {name}')
        for offset in range(0, size, USER):
            pos = (lba + offset//USER)*RAW
            chunk = data[offset:offset+USER]
            start = pos+START
            if image[start:start+len(chunk)] == chunk:
                continue
            image[start:start+len(chunk)] = chunk
            image[pos+2072:pos+RAW] = checksum(image[pos:pos+RAW])
