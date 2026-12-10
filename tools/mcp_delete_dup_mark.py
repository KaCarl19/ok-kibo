from src.kibo.kibo_marks import KiboMarks
KiboMarks.shared().delete('97a637b4a8c54d9e96b9b59296fbd1f0')
[(round(m['x']), round(m['y']), m['edge']) for m in KiboMarks.shared().marks('fls')]
