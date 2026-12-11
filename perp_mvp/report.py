"""Formatting and plotting helpers for the research report."""

import csv
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, FrameBreak, Image,
                                NextPageTemplate, PageBreak, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle)



def number(value, decimals=2, signed=False):
    if value is None:
        return 'н/д'
    pattern = f'+,.{decimals}f' if signed else f',.{decimals}f'
    return format(value, pattern).replace(',', '\u202f').replace('.', ',').replace('-', '−')


def read_csv(path):
    with path.open(newline='', encoding='utf-8') as stream:
        return list(csv.DictReader(stream))


def configure_fonts():
    font_dir = Path(matplotlib.get_data_path()) / 'fonts' / 'ttf'
    for name, suffix in [('Paper', ''), ('Paper-Bold', '-Bold'), ('Paper-Italic', '-Italic')]:
        pdfmetrics.registerFont(TTFont(name, str(font_dir / f'DejaVuSerif{suffix}.ttf')))
    pdfmetrics.registerFontFamily('Paper', normal='Paper', bold='Paper-Bold', italic='Paper-Italic')


def format_axis(axis):
    axis.spines[['right', 'top']].set_visible(False)
    axis.grid(axis='y', color='0.85', linewidth=.5)
    axis.set_axisbelow(True)
