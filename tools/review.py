"""Make a local bilingual review sheet. Source rows stay in sources/dialogue.tsv."""
import argparse
import collections
import re
import struct

from build import source, rows, WORK, choice_offsets, LEGEND
from pathlib import Path
from disc import extract


def inventory(volume):
    _,_,count,base,_ = struct.unpack_from('>5I',volume)
    for index in range(count):
        _,pos,size,_,name,length = struct.unpack_from('>6I',volume,20+24*index)
        path = volume[base+name:base+name+length-1].decode('cp932')
        if path.endswith(('.sol','.h')):
            yield base+pos,size,path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input',required=True,type=Path)
    args = parser.parse_args()
    image = source(args.input)
    volume = extract(image,94218,132314355)
    elf = extract(image,93632,1198768)
    entries = sorted(inventory(volume))
    choices = choice_offsets(volume)
    lines = ['file\toffset\tbytes\tvoice\ten\tru\tkind']
    for i,n,text in rows('interface.tsv'):
        en = elf[i:elf.index(0,i)].decode('cp932','replace').replace('\r','').replace('\n',r'\n')
        lines.append(f'SLUS_204.07\t{i:x}\t{n}\t\t{en}\t{text}\tинтерфейс')
    mapping = collections.defaultdict(list)
    for i,n,text in rows('dialogue.tsv'):
        mapping[i].append((n,text))
    quoted = re.compile(rb'"(@\d{3})?(' + re.escape(LEGEND) + rb'|[^"\0]*)"')
    for start,size,name in entries:
        for m in quoted.finditer(volume[start:start+size]):
            i = start+m.start(2)
            if i not in mapping:
                continue
            voice = (m[1] or b'').decode('ascii')
            en = m[2].decode('cp932')
            for n,text in mapping.pop(i):
                if n!=len(m[2]):
                    raise ValueError(hex(i))
                kind = 'ответ' if i in choices else 'реплика'
                lines.append(f'{name}\t{i:x}\t{n}\t{voice}\t{en}\t{text}\t{kind}')
    if mapping:
        raise ValueError(f'Строк вне сценариев: {len(mapping)}')
    WORK.mkdir(exist_ok=True)
    output = WORK/'bilingual.tsv'
    output.write_text('\n'.join(lines)+'\n','utf-8-sig')
    print(output,len(lines)-1)


if __name__=='__main__':
    main()
