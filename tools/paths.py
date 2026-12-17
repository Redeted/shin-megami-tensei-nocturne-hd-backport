"""Where the inputs are. backport.py sets these; the defaults are the development layout (tools next to the ISO,
inside the HD game's folder)."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.normpath(os.path.join(HERE, '..', 'work'))
ISO = os.environ.get('NOCTURNE_ISO') or os.path.normpath(os.path.join(HERE, '..', 'Shin Megami Tensei - Nocturne (USA).iso'))
HD = os.environ.get('NOCTURNE_HD') or os.path.normpath(os.path.join(HERE, '..', '..'))
HD_PC = os.path.join(HD, 'smt3hd_Data', 'StreamingAssets', 'PC')
