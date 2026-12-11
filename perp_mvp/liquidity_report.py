"""Build the revised five-page Russian whitepaper from the archived experiments."""
from datetime import datetime

from .report import (A4, TA_CENTER, BaseDocTemplate, Frame, FrameBreak, Image,
                     NextPageTemplate, PageBreak, PageTemplate, Paragraph,
                     ParagraphStyle, Spacer, Table, TableStyle, colors,
                     configure_fonts, format_axis, number, plt, read_csv)


def render(results, output, entry_results):
    configure_fonts()
    rows = read_csv(results/'summary.csv')
    records = read_csv(results/'trades.csv')
    lending = read_csv(results/'aave.csv')
    entry_rows = {(r['symbol'],r['period'],r['bps'],r['entry_policy']):r
                  for r in read_csv(entry_results/'summary.csv')}
    def item(symbol, period, mode='filtered', bps=3):
        return next(r for r in rows if (r['symbol'],r['period'],r['mode'],r['bps'])==(symbol,period,mode,str(bps)))
    def num(value, decimals=2):
        return number(float(value),decimals=decimals,signed=True) if value else 'н/д'
    first, second = 'Q4_2025','Q1_2026'
    exit_comparisons = [(s,q) for s in ('AIO','DAM') for q in (first,second)]
    entry_policies = ('original','second_minute','previous_minute_minimum')
    _, delayed_entry, limited_entry = entry_policies
    entry_cases = [('AIO',first,'IV 2025'),('AIO',second,'I 2026'),
                   ('DAM',first,'IV 2025'),('DAM',second,'I 2026'),('DAM','Q2_2026','II 2026')]

    def entry_total(rule, metric):
        return sum(int(entry_rows[s,q,'3',rule][metric]) for s,q,_ in entry_cases)

    delayed_unwinds = entry_total(delayed_entry,'unwind_count')
    limited_unwinds = entry_total(limited_entry,'unwind_count')
    delayed_pairs = entry_total(delayed_entry,'completed')
    limited_pairs = entry_total(limited_entry,'completed')

    def entry_pnl(symbol, period, rule):
        return num(entry_rows[symbol,period,'3',rule]['net'],3)

    def exit_counts(bps):
        differences = [float(item(s,q,bps=bps)['net'])-float(item(s,q,'filtered_early',bps)['net'])
                       for s,q in exit_comparisons]
        return sum(d>1e-8 for d in differences),sum(abs(d)<=1e-8 for d in differences)

    def completed_by_signal(symbol, period, rule):
        return {r['signal']:float(r['net']) for r in records
                if (r['symbol'],r['period'],r['mode'],r['bps'],r['status']) ==
                   (symbol,period,rule,'3','completed')}

    chart = results/'liquidity_equity.png'
    timeseries = read_csv(results/'equity.csv')
    with plt.rc_context({'font.family':'DejaVu Serif','font.size':8}):
        fig, axes = plt.subplots(2,1,figsize=(4.1,3.3),layout='constrained')
        for period, axis in zip((first,second),axes):
            for symbol, line in [('AIO','-'),('DAM','--'),('BTC',':')]:
                data=[r for r in timeseries if (r['symbol'],r['period'],r['mode'])==(symbol,period,'filtered')]
                axis.plot([datetime.fromisoformat(r['time']) for r in data],
                          [float(r['equity'])-10000 for r in data],linestyle=line,color='0.2',label=symbol)
            format_axis(axis)
            axis.set_ylabel('PnL, USDT')
            axis.set_title('IV квартал 2025' if period==first else 'I квартал 2026',loc='left',fontsize=8)
            axis.tick_params(axis='x',labelsize=6)
        axes[0].legend(loc='upper left',frameon=False,ncol=3)
        fig.savefig(chart,dpi=205)
        plt.close(fig)

    width,height = A4
    margin=42
    gap=16
    col=(width-2*margin-gap)/2
    styles={}
    for role,font,size,leading,space,center in [
        ('title','Paper',21,25,10,True), ('subtitle','Paper',11,14,8,True),
        ('head','Paper-Bold',11,14,8,True), ('body','Paper',10.4,13.0,8,False),
        ('small','Paper',9.1,11.8,7,False), ('cell','Paper',8.9,10.7,0,False),
        ('eq','Paper',11,17,9,True)]:
        styles[role]=ParagraphStyle(role,fontName=font,fontSize=size,leading=leading,spaceAfter=space,
                                    **({'alignment':TA_CENTER} if center else {}))
    story=[]
    def p(s, role='body'):
        story.append(Paragraph(s,styles[role]))
    def h(s):
        p(s,'head')
    def colbreak():
        story.append(FrameBreak())
    def page():
        story.append(PageBreak())
    def table(title, values, fractions):
        p(title,'small')
        grid=Table([[Paragraph(str(v),styles['cell']) for v in line] for line in values],
                   colWidths=[(col-12)*f for f in fractions],hAlign='LEFT')
        grid.setStyle(TableStyle([('LINEABOVE',(0,0),(-1,0),.7,colors.black),
            ('LINEBELOW',(0,0),(-1,0),.4,colors.black),('LINEBELOW',(0,-1),(-1,-1),.7,colors.black),
            ('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),3),
            ('RIGHTPADDING',(0,0),(-1,-1),3),('TOPPADDING',(0,0),(-1,-1),4),
            ('BOTTOMPADDING',(0,0),(-1,-1),4)]))
        story.extend([grid,Spacer(1,8)])

    p('Межбиржевой арбитраж финансирования<br/>с ограничением по ликвидности','title')
    p('Бессрочные фьючерсы BTC, AIO и DAM на Binance, Bybit и Gate','subtitle')
    story.append(NextPageTemplate('body'))
    colbreak()
    p('<b>Аннотация.</b> Проверяем, сохраняется ли чистый доход от разницы ставок финансирования '
      'между биржами, если размер сделки ограничен оборотом обеих площадок, а исполнения '
      'моделируются по исторической ленте. Размер ограничен 5% среднего минутного '
      'оборота менее ликвидной площадки. Позиция закрывается порциями через 24 часа. '
      'При поправке 3 б. п. за исполнение '
      f'результат варианта с фильтром на AIO составил {num(item("AIO",first)["net"])} и '
      f'{num(item("AIO",second)["net"])} USDT, на DAM — {num(item("DAM",first)["net"])} и '
      f'{num(item("DAM",second)["net"])} USDT за IV квартал 2025 и I квартал 2026 г. '
      'При одинаковом времени входа ограничение по меньшему объёму снизило число '
      f'закрытий после неполного входа с {delayed_unwinds} до {limited_unwinds}, '
      f'а число открытых пар с {delayed_pairs} до {limited_pairs}. '
      'Влияние на чистый PnL зависело от инструмента и периода.')
    p('<i>Ключевые слова.</i> Perp–Perp, funding, ликвидность, базис, частичное исполнение.','small')
    h('I. Постановка задачи')
    p('В паре линейных контрактов одинаковый объём в монетах устраняет общую ценовую '
      'компоненту. Расхождение цен двух контрактов меняет PnL. Прогноз выплат должен покрывать '
      'четыре исполнения, а вариант с фильтром также требует запас на движение базиса.')
    p('Цель исследования — измерить чистый денежный результат после введения одного общего '
      'объёма, который учитывает оборот обеих площадок. Все заявки симулируются.')
    colbreak()
    h('II. Отбор инструментов')
    p('В сентябрьском отборе сравнивались число непересекающихся входов и наибольший '
      'прогнозный спред после затрат. AIO и DAM входят в группу контрактов, запущенных '
      'в августе 2025 г. Предыдущий анализ выявил прибыльные отдельные сделки AIO и '
      'положительный расчётный PnL DAM по часовым ценам. BTC на Binance и Bybit служит контролем.')
    table('<b>Таблица I.</b> Торговые пары.',[
        ['Актив','Площадки','Шаг объёма'],['BTC','Binance / Bybit','0,001'],
        ['AIO','Binance / Bybit','10'],['DAM','Binance / Gate','100']],[.18,.55,.27])
    p('Новый протокол сравнивает именно эти три инструмента. Результаты двух кварталов '
      'предшествующего поиска уже были известны при выборе AIO и DAM. Этот повторный '
      'прогон оценивает последствия более строгого исполнения на выбранных рынках.')
    p('Krestenko и соавт. [1] рассматривают связь между стоимостью исполнения, запасом '
      'залога и доходом в spot–perp. Здесь обе позиции являются бессрочными, расчёт '
      'учитывает независимые выплаты, залоги и ограничения двух бирж.')

    page()
    h('III. Сигнал и денежные потоки')
    p('Пусть s = +1 означает длинную позицию на первой площадке и короткую на второй. '
      'При s = −1 направление меняется. В час t берём последнее завершённое начисление '
      'строго до сигнала на каждой бирже. Число предстоящих выплат прогнозируем по двум '
      'последним наблюдаемым временам расчёта.')
    p('S(s) = −Σ d<sub>i</sub> P<sub>i</sub> r<sub>i</sub> n<sub>i</sub> − C − β<sub>s</sub>P̄. (1)','eq')
    p('Здесь d<sub>1</sub> = s, d<sub>2</sub> = −s, P<sub>i</sub> — цена последнего закрытия, '
      'r<sub>i</sub> — ставка, n<sub>i</sub> — ожидаемое число начислений и C — оценка комиссий '
      'и исполнения на единицу актива. В базовом варианте β равно нулю. Выбираем '
      'максимальную положительную оценку.')
    p('Фильтр использует 90-й процентиль неблагоприятного 24-часового движения '
      'межбиржевого базиса, нормированного на среднюю цену двух контрактов. Буфер '
      'оценён на 696 перекрывающихся окнах сентября и фиксирован в обоих кварталах.')
    p('F<sub>i,k</sub> = −Q<sub>i,k−</sub>M<sub>i,k</sub>r<sub>i,k</sub>. (2)','eq')
    p('Q — подписанный открытый объём до начисления, M — расчётная цена, r — фактическая '
      'ставка. Раздельные счета по 4 750 USDT дают предельное начальное плечо 1×. '
      'Резерв 500 USDT входит в знаменатель доходности.')
    colbreak()
    h('IV. Ограничение объёма')
    p('Часовой оборот V измеряется в базовой монете. Для Gate объём в контрактах '
      'переводится в DAM по множителю 100. До подачи заявки считаем средний минутный '
      'оборот за 24 полностью прошедших часа.')
    p('L<sub>i,t</sub> = 0,05 × Σ V<sub>i,t−k</sub> / 1 440, k = 1…24. (3)','eq')
    p('q = ⌊min(L<sub>1</sub>, L<sub>2</sub>, M<sub>1</sub>, M<sub>2</sub>, q<sub>max</sub>)/Δq⌋Δq. (4)','eq')
    p('Здесь M<sub>i</sub> — лимит объёма по залогу с резервом на комиссии, '
      'q<sub>max</sub> — общий биржевой лимит, Δq — общий шаг лота. При объёме ниже '
      'минимума заявка пропускается. При отсутствии часовой сделки пропущенный оборот '
      'равен нулю. При отсутствии предыдущего закрытия сигнал пропускается.')
    p('В исходном варианте размер определяем по формуле (4). При исполнении '
      'лимит участия составляет 10% объёма сделок той же стороны агрессора. '
      'Доступный объём округляем вниз по общему шагу лота.')
    p('<b>Вход по меньшему объёму.</b> С 6-й секунды до конца первой минуты '
      'оцениваем доступный объём на каждой стороне по тому же лимиту участия. '
      'На 6-й секунде второй минуты выставляем две заявки на минимум из этих '
      'двух объёмов и лимита q. Если размер ниже биржевого минимума, вход пропускаем.')
    p('Сценарные поправки составляют 3 и 6 б. п. на одно исполнение. '
      'К цене покупки прибавляем поправку, из цены продажи вычитаем. Комиссии '
      'составляют 5 б. п. на Binance, 5,5 на Bybit и 7,5 на Gate.')

    page()
    h('V. Частичные исполнения')
    p('Исходные заявки направляем через час после сигнала, на 6-й секунде '
      'соответствующего часа. Для исходного входа срок истекает в конце первой минуты, '
      'для входа по меньшему объёму в конце второй. Пара открыта после полного '
      'исполнения обеих заявок. При недоборе отменяем остатки и закрываем набранные части '
      'по встречным сделкам.')
    p('Плановый выход запускается через 24 часа после часа входа. Размер следующей '
      'порции ограничен 10% объёма сделок нужной стороны за предыдущую минуту '
      'на каждой бирже. При равных остатках выставляем одинаковый объём на обеих '
      'площадках. При разном исполнении сначала закрываем отстающую ногу.')
    p('В сравнительном варианте тот же механизм запускается раньше, если базис '
      'изменился в пользу позиции на 20 б. п. от среднего номинала ноги при входе. '
      'Этот порог проверяется по последним закрытым часовым свечам. При отсутствии '
      'сигнала срабатывает 24-часовой таймер.')
    p('Funding начисляется на фактический остаток на часовом событии. Для Binance '
      'используется расчётная цена из записи выплаты, для Bybit и Gate — первая '
      'расчётная цена часа. При проверке маржи применяем экстремум расчётной цены '
      'и порог 0,5%. Если закрытие не подтверждается или пробивается порог, '
      'итог прогона помечается как недоступный.')
    p('Порции могут исполняться до 24 часов после планового выхода. Новые входы '
      'возможны только после закрытия остатков. При отмене частичного входа '
      'сначала выделяем 15 минут на закрытие, затем используем резервное окно. '
      'Все издержки этих операций входят в PnL.')
    colbreak()
    h('VI. Данные и ориентиры')
    p('Торговые и расчётные цены, ставки funding и сделки получены из открытых '
      'источников Binance, Bybit и Gate [2–4]. Binance публикует агрегированные '
      'сделки, Bybit и Gate — записи ленты. Записи RPI исключены. Для '
      'воспроизведения сохранены все окна исполнения, включая окна без сделок, '
      'ссылки и контрольные суммы загруженных ответов.')
    p('Историческая лента показывает цены и размеры сделок других участников. '
      'Она не восстанавливает позицию заявки в очереди и реакцию рынка на '
      'новый ордер. Сравнение чувствительно к доле участия, допуску по времени '
      'и точности исторических биржевых параметров.')
    p('Статический ориентир выбирает направление один раз по прогнозу в начале '
      'квартала и держит фиксированную пару без ребалансировки. Вход и закрытие '
      'проверяются тем же протоколом. Закрытие планируется за 25 часов до конца '
      'квартала, чтобы оставить резерв времени на остатки.')
    p('Fractal проводит комиссии, реализованный PnL и funding через два отдельных счёта. '
      'Второй ориентир — размещение USDT в Aave V3 Ethereum на весь квартал. '
      'Результат определяется отношением показателей getReserveNormalizedIncome '
      'на границах периода [5]. Газ задан по 10 USDT на вход и выход.')

    page()
    h('VII. Чистый результат')
    def lines(period):
        return [[s, num(item(s,period,'funding')['net']),num(item(s,period)['net']),
                 item(s,period)['wins']+'/'+item(s,period)['completed']]
                for s in ('BTC','AIO','DAM')]
    table('<b>Таблица II.</b> IV квартал 2025 г., USDT.',[
        ['Актив','Базовая','С фильтром','Плюс/всего']]+lines(first),[.16,.25,.28,.31])
    table('<b>Таблица III.</b> I квартал 2026 г., USDT.',[
        ['Актив','Базовая','С фильтром','Плюс/всего']]+lines(second),[.16,.25,.28,.31])
    p('В последней колонке учитываются полностью открытые пары с фильтром. '
      'В PnL также входят отменённые пары с частичным исполнением. Начальный '
      'капитал каждого отдельного прогона составляет 10 000 USDT.','small')
    table('<b>Таблица IV.</b> Чувствительность PnL фильтра, USDT.',[
        ['б. п.','AIO IV','AIO I','DAM IV','DAM I']]+
        [[bps]+[num(item(s,q,bps=bps)['net']) for s in ('AIO','DAM') for q in (first,second)]
        for bps in (3,6)],[.15,.2125,.2125,.2125,.2125])
    colbreak()
    story.append(Image(str(chart),width=col-12,height=(col-12)*3.3/4.1))
    p('<b>Рис. 1.</b> Накопленный PnL при исходном входе с фильтром и поправке '
      '3 б. п. за исполнение. График учитывает открытые и закрытые позиции.','small')
    table('<b>Таблица V.</b> Пассивные ориентиры, USDT.',[
        ['Ориентир','IV кв. 2025','I кв. 2026']]+
        [[f'Статика {s}',num(item(s,first,'static')['net']),num(item(s,second,'static')['net'])]
         for s in ('BTC','AIO','DAM')]+
        [['Aave с газом',*[num(r['net_after_gas']) for r in lending]]],[.40,.30,.30])
    p('В статических прогонах также учитываются входы, прерванные из-за частичных '
      'исполнений. Статус и объём каждой ноги приведены в журнале.','small')

    page()
    h('VIII. Сравнение правил выхода')
    comparison = [['Актив','Кв.','Таймер','20 б. п.','Ранних']]
    for symbol in ('AIO','DAM'):
        for period,short in ((first,'IV'),(second,'I')):
            timed, early = item(symbol,period), item(symbol,period,'filtered_early')
            comparison.append([symbol,short,num(timed['net']),num(early['net']),
                               early['early_exits']+'/'+early['completed']])
    table('<b>Таблица VI.</b> Два правила выхода при лимите 5%, PnL в USDT.',
          comparison,[.16,.12,.23,.24,.25])
    wins3,_ = exit_counts(3)
    wins6,ties6 = exit_counts(6)
    p(f'При 3 б. п. за исполнение таймер дал более высокий итог в {wins3} из 4 '
      f'сравнений. При 6 б. п. число таких сравнений равно {wins6} при {ties6} '
      'совпавших результатах. На BTC входов не было ни при одном правиле.')
    p('Ранние выходы меняют набор последующих входов. Сверяем сделки IV квартала '
      'с совпавшим временем сигнала.')
    for symbol in ('AIO','DAM'):
        timed = completed_by_signal(symbol,first,'filtered')
        early = completed_by_signal(symbol,first,'filtered_early')
        common = sorted(timed.keys() & early.keys())
        p(f'{symbol}, {len(common)} пар. Чистый PnL по таймеру '
          f'{num(sum(timed[t] for t in common))} USDT, при раннем выходе '
          f'{num(sum(early[t] for t in common))} USDT.','small')
    h('IX. Сравнение правил входа')
    entry_table = [['Актив, квартал','1-я мин.','2-я мин.','2-я мин.<br/>с лимитом']]
    for symbol,period,quarter in entry_cases:
        entry_table.append([f'{symbol} {quarter}'] +
                           [entry_pnl(symbol,period,rule) for rule in entry_policies])
    table('<b>Таблица VII.</b> PnL трёх правил входа (USDT), 3 б. п. за исполнение.',
          entry_table,[.31,.21,.21,.27])
    p('На AIO в I квартале перенос входа на вторую минуту изменил PnL с '
      f'{entry_pnl("AIO",second,"original")} до {entry_pnl("AIO",second,delayed_entry)} USDT. '
      'При том же времени подачи ограничение объёма изменило итог с '
      f'{entry_pnl("AIO",second,delayed_entry)} до {entry_pnl("AIO",second,limited_entry)} USDT.','small')
    p('По DAM во II квартале данные доступны до 29 апреля. У BTC и AIO во II квартале '
      'итог по всем вариантам равен нулю. Новое правило оценено ретроспективно.','small')
    colbreak()
    h('X. Заключение')
    def unwound(symbol, period):
        return sum(float(r['net']) for r in records if r['symbol']==symbol and r['period']==period
                   and r['mode']=='filtered' and r['bps']=='3' and r['status']=='unwound')
    p(f'В I квартале закрытие частичных входов стоило {number(abs(unwound("AIO",second)))} USDT '
      f'на AIO и {number(abs(unwound("DAM",second)))} USDT на DAM. При выходе порциями '
      'поддерживаем равный объём ног с поправкой на очередность исполнений. '
      'До завершения встречного ордера остаётся направленная экспозиция.')
    p(f'При входе на второй минуте ограничение по меньшему объёму снизило число '
      f'закрытий после неполного входа с {delayed_unwinds} до {limited_unwinds}. '
      f'Число полностью открытых пар сократилось с {delayed_pairs} до {limited_pairs}. '
      'Равенство исполнений зависит от ликвидности в момент отправки заявок.')
    p('На DAM во II квартале при входе на второй минуте лимит улучшил PnL с '
      f'{entry_pnl("DAM","Q2_2026",delayed_entry)} до {entry_pnl("DAM","Q2_2026",limited_entry)} USDT. '
      f'Исходный вход на первой минуте принёс {entry_pnl("DAM","Q2_2026","original")} USDT. '
      'Эффект ограничения на PnL зависел от инструмента и периода.')
    h('Источники')
    references=[
        ('Krestenko A., Butov M., Berezovskiy R., Bolotin D. Dynamic Collateral Control for Permissionless Spot Perpetual Basis Trading. arXiv:2605.05089v1.',
         'https://arxiv.org/abs/2605.05089v1'),
        ('Binance. Публичные исторические данные торгов и агрегированных сделок.',
         'https://github.com/binance/binance-public-data'),
        ('Bybit. Исторические сделки, свечи и ставки финансирования.',
         'https://public.bybit.com/trading/AIOUSDT/'),
        ('Gate. Форматы архивов ставок, расчётных цен и сделок.',
         'https://www.gate.com/announcements/article/21688'),
        ('Aave. Контракт Pool V3 и индекс дохода резерва.',
         'https://aave.com/docs/aave-v3/smart-contracts/pool')]
    for n,(label,url) in enumerate(references,1):
        p(f'[{n}] <link href="{url}">{label}</link>','small')
    p('Команды воспроизведения, данные и журналы исполнения доступны в репозитории. '
      'Сравнение правил входа сохранено в results/entry_comparison/summary.csv.','small')

    def footer(canvas,doc):
        canvas.setFont('Paper',9)
        canvas.drawCentredString(width/2,25,str(doc.page))
    def body(top):
        return [Frame(margin+i*(col+gap),44,col,top-44,id=f'body{i}') for i in (0,1)]
    doc=BaseDocTemplate(str(output),pagesize=A4,title='Арбитраж ставок финансирования с ограничением по ликвидности',
                        author='Исследовательский проект DeFi Strategy',lang='ru-RU')
    doc.addPageTemplates([PageTemplate('first',[Frame(margin,height-145,width-2*margin,109,id='title'),
                                                *body(height-146)],onPage=footer),
                          PageTemplate('body',body(height-44),onPage=footer)])
    doc.build(story)
