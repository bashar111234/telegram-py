from flask import Flask
import threading
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
import requests
import os
import json
from datetime import datetime
from collections import defaultdict

# مكتبات الـ PDF وتعديل النصوص العربية
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import arabic_reshaper
from bidi.algorithm import get_display

TOKEN = "8976298818:AAGIzhlIz0D748BfRyCGehX9U5culBetByU"
SHEET_URL = "https://script.google.com/macros/s/AKfycbwDjQB7qeYUbO1fvK2-UuFKZKOs-9u-H_gsScKYVTqE91u2YW7JvUH0k5Od4nmxrwT56w/exec"
NAMES_FILE = "device_names.json"
HIDDEN_FILE = "hidden_devices.json"

bot = telebot.TeleBot(TOKEN)
user_data = {}

# تحميل الأسماء المخصصة للأجهزة من الملف إن وجدت
def load_device_names():
    if os.path.exists(NAMES_FILE):
        try:
            with open(NAMES_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_device_names(names):
    with open(NAMES_FILE, 'w', encoding='utf-8') as f:
        json.dump(names, f, ensure_ascii=False, indent=4)

custom_names = load_device_names()

# تحميل الأجهزة المخفية/المحذوفة
def load_hidden_devices():
    if os.path.exists(HIDDEN_FILE):
        try:
            with open(HIDDEN_FILE, 'r', encoding='utf-8') as f:
                return set(json.load(f))
        except:
            return set()
    return set()

def save_hidden_devices(hidden_set):
    with open(HIDDEN_FILE, 'w', encoding='utf-8') as f:
        json.dump(list(hidden_set), f, ensure_ascii=False, indent=4)

hidden_devices = load_hidden_devices()

# تسجيل خط Tahoma الداعم للعربية من ويندوز
try:
    pdfmetrics.registerFont(TTFont('Tahoma', 'C:/Windows/Fonts/tahoma.ttf'))
    ARABIC_FONT = 'Tahoma'
except:
    ARABIC_FONT = 'Helvetica'

def ar(text):
    """دالة لمعالجة النصوص العربية داخل ملفات الـ PDF فقط"""
    if ARABIC_FONT == 'Tahoma' and text:
        try:
            reshaped = arabic_reshaper.reshape(str(text))
            return get_display(reshaped)
        except:
            return text
    return text

MONTH_MAP = {
    'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
    'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
    'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
}

def get_month_num(date_str):
    if not date_str: 
        return ''
    prefix = str(date_str).lower().strip()[:3]
    return MONTH_MAP.get(prefix, '')

def get_sheet_data():
    try:
        response = requests.get(SHEET_URL)
        if response.status_code == 200:
            return response.json()
    except Exception as e:
        print(f"Error fetching data: {e}")
    return []

def get_all_device_keys(rows):
    """استخراج جميع أعمدة الأجهزة (VLANs) ما عدا المخفية"""
    device_keys = set()
    for r in rows:
        for k in r.keys():
            if str(k).lower().startswith("vlan"):
                device_keys.add(str(k).lower())
                
    # استبعاد الأجهزة المخفية
    device_keys = [k for k in device_keys if k not in hidden_devices]
    
    def vlan_sort_key(k):
        try:
            return int(''.join(filter(str.isdigit, k)))
        except:
            return 0
    return sorted(list(device_keys), key=vlan_sort_key)

def get_device_display_name(vlan_key):
    """إرجاع الاسم المخصص للجهاز إن وجد، وإلا الاسم الافتراضي"""
    if vlan_key in custom_names and custom_names[vlan_key]:
        return f"{custom_names[vlan_key]} ({vlan_key.upper()})"
    dev_num = ''.join(filter(str.isdigit, vlan_key))
    return f"جهاز {dev_num}"

def parse_mb(val_str):
    try:
        if not val_str:
            return 0.0
        val_str = str(val_str).upper().replace("MB", "").replace("GB", "").strip()
        val = float(val_str)
        if "GB" in str(val_str):
            val *= 1024
        return val
    except:
        return 0.0

def format_traffic(mb_val):
    if mb_val >= 1024:
        return f"{mb_val / 1024:.2f} GB"
    else:
        return f"{mb_val:.1f} MB"

def compute_intervals(rows, target):
    intervals = []
    prev_val = None
    for r in rows:
        d = r.get('Date', '')
        val = parse_mb(r.get(target, "0"))
        if prev_val is not None:
            diff = val - prev_val
            if diff >= 0:
                intervals.append((d, diff))
            else:
                intervals.append((d, val))
        else:
            intervals.append((d, 0.0))
        prev_val = val
    return intervals

def get_daily_totals(rows, target):
    intervals = compute_intervals(rows, target)
    daily = defaultdict(float)
    for d, diff in intervals:
        daily[d] += diff
    return daily

def get_monthly_totals(rows, target):
    daily = get_daily_totals(rows, target)
    monthly = defaultdict(float)
    for d, mb in daily.items():
        m_num = get_month_num(d)
        if m_num:
            monthly[m_num] += mb
    return monthly

def safe_edit(chat_id, message_id, text, markup=None, parse_mode="HTML"):
    try:
        bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, reply_markup=markup, parse_mode=parse_mode)
    except Exception as e:
        pass

@bot.message_handler(commands=['start', 'help'])
def send_welcome(message):
    show_main_menu(message.chat.id, message.message_id, edit=False, page=1)

def show_main_menu(chat_id, message_id=None, edit=True, page=1):
    rows = get_sheet_data()
    all_devices = get_all_device_keys(rows)
    if not all_devices and not hidden_devices:
        all_devices = [f"vlan{i}" for i in range(1, 31)]
        
    per_page = 15
    total_pages = max(1, (len(all_devices) + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    
    start_idx = (page - 1) * per_page
    end_idx = start_idx + per_page
    current_page_devices = all_devices[start_idx:end_idx]

    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("📊 تقرير شامل لكل الأجهزة", callback_data="report_all_menu"))
    markup.add(InlineKeyboardButton("➕ إضافة جهاز (إظهار جهاز مخفي)", callback_data="add_device_prompt"))
    
    devices_buttons = []
    for vlan in current_page_devices:
        label = get_device_display_name(vlan)
        dev_id = ''.join(filter(str.isdigit, vlan))
        devices_buttons.append(InlineKeyboardButton(label, callback_data=f"dev_{dev_id}"))
    
    for j in range(0, len(devices_buttons), 3):
        markup.row(*devices_buttons[j:j+3])
        
    # أزرار التنقل بين الصفحات
    nav_buttons = []
    if page > 1:
        nav_buttons.append(InlineKeyboardButton("⬅️ السابق", callback_data=f"page_{page-1}"))
    nav_buttons.append(InlineKeyboardButton(f"📄 صفحة {page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav_buttons.append(InlineKeyboardButton("التالي ➡️", callback_data=f"page_{page+1}"))
    if nav_buttons:
        markup.row(*nav_buttons)
        
    text = f"🌐 **لوحة تحكم شبكة القناص**\nاختر الجهاز المطلوب أو التقرير الشامل (الصفحة {page} من {total_pages}):"
    
    if edit:
        safe_edit(chat_id, message_id, text, markup=markup)
    else:
        bot.send_message(chat_id, text, reply_markup=markup, parse_mode="Markdown")

@bot.callback_query_handler(func=lambda call: call.data.startswith("page_"))
def paginate_devices(call):
    bot.answer_callback_query(call.id)
    page = int(call.data.split("_")[1])
    show_main_menu(call.message.chat.id, call.message.message_id, edit=True, page=page)

@bot.callback_query_handler(func=lambda call: call.data == "noop")
def noop_handler(call):
    bot.answer_callback_query(call.id)

# --- نظام إضافة جهاز (إظهار جهاز مخفي) ---
@bot.callback_query_handler(func=lambda call: call.data == "add_device_prompt")
def prompt_add_device(call):
    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    user_data[chat_id] = {"action": "waiting_device_to_add"}
    bot.send_message(chat_id, "➕ أرسل اسم الجهاز أو رقمه الموجود في ملف الاكسل (مثال: VLAN2 أو vlan2 أو 2):")

@bot.message_handler(func=lambda m: user_data.get(m.chat.id, {}).get("action") == "waiting_device_to_add")
def process_add_device(message):
    chat_id = message.chat.id
    dev_input = message.text.strip().lower()
    
    if not dev_input.startswith("vlan"):
        dev_input = f"vlan{dev_input}"
        
    if dev_input in hidden_devices:
        hidden_devices.remove(dev_input)
        save_hidden_devices(hidden_devices)
        bot.send_message(chat_id, f"✅ تم إعادة إظهار الجهاز **{dev_input.upper()}** بنجاح في القائمة الرئيسية.")
    else:
        rows = get_sheet_data()
        all_keys = set()
        for r in rows:
            for k in r.keys():
                if str(k).lower().startswith("vlan"):
                    all_keys.add(str(k).lower())
                    
        if dev_input in all_keys:
            bot.send_message(chat_id, f"ℹ️ الجهاز **{dev_input.upper()}** موجود مسبقاً في القائمة ولم يكن مخفياً.")
        else:
            bot.send_message(chat_id, f"⚠️ تنبيه: الجهاز **{dev_input.upper()}** غير مطابقة لأي عمود موجود حالياً في ملف الإكسل.")
            
    user_data[chat_id] = {}
    show_main_menu(chat_id, None, edit=False, page=1)

@bot.callback_query_handler(func=lambda call: call.data == "report_all_menu")
def report_all_menu(call):
    bot.answer_callback_query(call.id, "جاري فتح خيارات التقرير الشامل...")
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    user_data[chat_id] = {"target": "all"}
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("📅 تقرير يومي PDF (لكل الأجهزة)", callback_data="pdf_all_daily"))
    markup.add(InlineKeyboardButton("🗓️ تقرير شهري PDF (لكل الأجهزة)", callback_data="all_time_monthly"))
    markup.add(InlineKeyboardButton("📈 تقرير سنوي PDF (لكل الأجهزة)", callback_data="all_time_yearly"))
    markup.add(InlineKeyboardButton("🔙 رجوع", callback_data="back_home"))
    
    safe_edit(chat_id, message_id, "📊 **اختر الفترة الزمنية للتقرير الشامل لجميع الأجهزة:**", markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("dev_"))
def select_timeframe(call):
    bot.answer_callback_query(call.id, "جاري التحميل...")
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    dev_id = call.data.split("_")[1]
    target = f"vlan{dev_id}"
    user_data[chat_id] = {"target": target}
    
    display_name = get_device_display_name(target)
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("📅 يومي", callback_data="time_daily"))
    markup.add(InlineKeyboardButton("🗓️ شهري", callback_data="time_monthly"))
    markup.add(InlineKeyboardButton("📈 سنوي", callback_data="time_yearly"))
    markup.add(InlineKeyboardButton("✏️ تعديل اسم الجهاز", callback_data=f"rename_{target}"))
    markup.add(InlineKeyboardButton("🗑️ حذف (إخفاء) الجهاز", callback_data=f"hide_{target}"))
    markup.add(InlineKeyboardButton("🔙 رجوع", callback_data="back_home"))
    
    safe_edit(chat_id, message_id, f"💻 **تقارير الجهاز: {display_name}**\nاختر المطلوب:", markup=markup)

# --- نظام إخفاء (حذف) الجهاز ---
@bot.callback_query_handler(func=lambda call: call.data.startswith("hide_"))
def hide_device(call):
    bot.answer_callback_query(call.id, "تم إخفاء الجهاز من القائمة بنجاح.")
    chat_id = call.message.chat.id
    target = call.data.split("_")[1]
    
    hidden_devices.add(target)
    save_hidden_devices(hidden_devices)
    
    show_main_menu(chat_id, call.message.message_id, edit=True, page=1)

# --- نظام تعديل وتسمية الأجهزة ---
@bot.callback_query_handler(func=lambda call: call.data.startswith("rename_"))
def start_rename_device(call):
    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    target = call.data.split("_")[1]
    user_data[chat_id] = {"action": "waiting_new_name", "target": target}
    
    display_name = get_device_display_name(target)
    bot.send_message(chat_id, f"✏️ أرسل الاسم الجديد لجهاز ({display_name}):\n(مثال: اشتراك_محمد / مكتب_الادارة)")

@bot.message_handler(func=lambda m: user_data.get(m.chat.id, {}).get("action") == "waiting_new_name")
def save_device_custom_name(message):
    chat_id = message.chat.id
    target = user_data[chat_id].get("target")
    new_name = message.text.strip()
    
    custom_names[target] = new_name
    save_device_names(custom_names)
    
    user_data[chat_id] = {}
    bot.send_message(chat_id, f"✅ تم تحديث اسم الجهاز بنجاح وأصبح: **{new_name} ({target.upper()})**", parse_mode="Markdown")
    show_main_menu(chat_id, None, edit=False, page=1)

@bot.callback_query_handler(func=lambda call: call.data == "time_daily")
def show_daily_report(call):
    bot.answer_callback_query(call.id, "جاري تجهيز التقرير اليومي...")
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    target = user_data.get(chat_id, {}).get("target", "vlan2")
    
    rows = get_sheet_data()
    if not rows:
        return
    
    latest_date = rows[-1].get('Date', '')
    daily_dict = get_daily_totals(rows, target)
    total_mb = daily_dict.get(latest_date, 0.0)
    display_name = get_device_display_name(target)
    
    text = f"📅 **التقرير اليومي**\n💻 الجهاز: {display_name}\n📅 التاريخ: {latest_date}\n📈 الاستهلاك: <code>{format_traffic(total_mb)}</code>"
    
    markup = InlineKeyboardMarkup()
    dev_num = ''.join(filter(str.isdigit, target))
    markup.add(InlineKeyboardButton("🔙 رجوع", callback_data=f"dev_{dev_num}"))
    safe_edit(chat_id, message_id, text, markup=markup)

@bot.callback_query_handler(func=lambda call: call.data in ["time_monthly", "all_time_monthly"])
def select_month(call):
    is_all = call.data.startswith("all_")
    bot.answer_callback_query(call.id, "اختر الشهر...")
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    
    prefix = "m_all_" if is_all else "month_"
    target = user_data.get(chat_id, {}).get("target", "vlan2")
    dev_num = ''.join(filter(str.isdigit, target))
    back_target = "report_all_menu" if is_all else f"dev_{dev_num}"
    
    months = [
        ("يناير", "01"), ("فبراير", "02"), ("مارس", "03"),
        ("أبريل", "04"), ("مايو", "05"), ("يونيو", "06"),
        ("يوليو", "07"), ("أغسطس", "08"), ("سبتمبر", "09"),
        ("أكتوبر", "10"), ("نوفمبر", "11"), ("ديسمبر", "12")
    ]
    
    markup = InlineKeyboardMarkup()
    row = []
    for name, code in months:
        row.append(InlineKeyboardButton(name, callback_data=f"{prefix}{code}"))
        if len(row) == 3:
            markup.row(*row)
            row = []
    if row:
        markup.row(*row)
        
    markup.add(InlineKeyboardButton("🔙 رجوع", callback_data=back_target))
    safe_edit(chat_id, message_id, "🗓️ **اختر الشهر المطلوب:**", markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("month_") or call.data.startswith("m_all_"))
def show_monthly_summary(call):
    is_all = call.data.startswith("m_all_")
    bot.answer_callback_query(call.id, "جاري إعداد ملخص الشهر...")
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    month_code = call.data.split("_")[-1]
    target = user_data.get(chat_id, {}).get("target", "vlan2")
    
    rows = get_sheet_data()
    month_names = {
        "01": "يناير", "02": "فبراير", "03": "مارس", "04": "أبريل",
        "05": "مايو", "06": "يونيو", "07": "يوليو", "08": "أغسطس",
        "09": "سبتمبر", "10": "أكتوبر", "11": "نوفمبر", "12": "ديسمبر"
    }
    m_name = month_names.get(month_code, month_code)
    display_name = get_device_display_name(target)
    
    markup = InlineKeyboardMarkup()
    if is_all:
        text = f"📊 **التقرير الشهري الشامل (شهر {m_name})**\nاضغط أدناه لتحميل تقرير الـ PDF لجميع الأجهزة:"
        markup.add(InlineKeyboardButton("📄 تحميل PDF الشامل (شهري)", callback_data=f"pdf_all_month_{month_code}"))
        markup.add(InlineKeyboardButton("🔙 رجوع", callback_data="report_all_menu"))
    else:
        month_rows = [r for r in rows if get_month_num(r.get('Date', '')) == month_code]
        daily_dict = get_daily_totals(month_rows, target)
        total_mb = sum(daily_dict.values())
        text = f"📊 **التقرير الشهري (شهر {m_name})**\n💻 الجهاز: {display_name}\n📈 إجمالي الاستهلاك: <code>{format_traffic(total_mb)}</code>"
        markup.add(InlineKeyboardButton("📄 إرسال كـ PDF (مفصل بالأيام)", callback_data=f"pdf_month_{month_code}"))
        markup.add(InlineKeyboardButton("🔙 رجوع", callback_data="time_monthly"))
        
    safe_edit(chat_id, message_id, text, markup=markup)

@bot.callback_query_handler(func=lambda call: call.data in ["time_yearly", "all_time_yearly"])
def show_yearly_report(call):
    is_all = call.data.startswith("all_")
    bot.answer_callback_query(call.id, "جاري إعداد التقرير السنوي...")
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    target = user_data.get(chat_id, {}).get("target", "vlan2")
    
    rows = get_sheet_data()
    markup = InlineKeyboardMarkup()
    display_name = get_device_display_name(target)
    dev_num = ''.join(filter(str.isdigit, target))
    
    if is_all:
        text = "📈 **التقرير السنوي الشامل لجميع الأجهزة**\nاضغط أدناه لتحميل تقرير الـ PDF السنوي لجميع الأجهزة:"
        markup.add(InlineKeyboardButton("📄 تحميل PDF الشامل (سنوي)", callback_data="pdf_all_yearly"))
        markup.add(InlineKeyboardButton("🔙 رجوع", callback_data="report_all_menu"))
    else:
        monthly_dict = get_monthly_totals(rows, target)
        total_mb = sum(monthly_dict.values())
        text = f"📈 **التقرير السنوي الإجمالي**\n💻 الجهاز: {display_name}\n📈 إجمالي استهلاك السنة: <code>{format_traffic(total_mb)}</code>"
        markup.add(InlineKeyboardButton("📄 إرسال تقرير السنة كـ PDF", callback_data="pdf_yearly"))
        markup.add(InlineKeyboardButton("🔙 رجوع", callback_data=f"dev_{dev_num}"))
        
    safe_edit(chat_id, message_id, text, markup=markup)

# --- دوال إنشاء ملفات الـ PDF الاحترافية ---

def create_pdf_header(doc_title, date_str):
    styles = getSampleStyleSheet()
    header_style = ParagraphStyle(
        'HeaderStyle',
        parent=styles['Heading1'],
        fontName=ARABIC_FONT,
        fontSize=16,
        leading=22,
        alignment=1
    )
    sub_style = ParagraphStyle(
        'SubStyle',
        parent=styles['Normal'],
        fontName=ARABIC_FONT,
        fontSize=11,
        leading=16,
        alignment=1
    )
    
    elements = []
    elements.append(Paragraph(ar("شبكة القناص - Qanasnet"), header_style))
    elements.append(Spacer(1, 4))
    elements.append(Paragraph(ar(f"نوع التقرير: {doc_title} | تاريخ الإصدار: {date_str}"), sub_style))
    elements.append(Spacer(1, 15))
    return elements

@bot.callback_query_handler(func=lambda call: call.data.startswith("pdf_month_"))
def send_monthly_pdf(call):
    bot.answer_callback_query(call.id, "⏳ جاري تصميم وتجهيز ملف الـ PDF...")
    chat_id = call.message.chat.id
    month_code = call.data.split("_")[2]
    target = user_data.get(chat_id, {}).get("target", "vlan2")
    rows = get_sheet_data()
    
    month_rows = [r for r in rows if get_month_num(r.get('Date', '')) == month_code]
    daily_dict = get_daily_totals(month_rows, target)
    display_name = get_device_display_name(target)
    
    filename = f"monthly_report_{target}.pdf"
    doc = SimpleDocTemplate(filename, pagesize=letter)
    elements = create_pdf_header(f"شهري مفصل ({display_name}) - شهر {month_code}", datetime.now().strftime('%Y-%m-%d'))
    
    table_data = [[ar("التاريخ (Date)"), ar("الاستهلاك اليومي (Usage)")]]
    total_mb = 0.0
    for d, mb in sorted(daily_dict.items()):
        table_data.append([d, format_traffic(mb)])
        total_mb += mb
        
    table_data.append([ar("إجمالي الشهر (Total)"), format_traffic(total_mb)])
    
    t = Table(table_data, colWidths=[220, 220])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#1A365D")),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('FONTNAME', (0,0), (-1,0), ARABIC_FONT),
        ('FONTNAME', (0,1), (-1,-1), ARABIC_FONT),
        ('BOTTOMPADDING', (0,0), (-1,0), 6),
        ('GRID', (0,0), (-1,-1), 1, colors.HexColor("#CBD5E0"))
    ]))
    
    elements.append(t)
    doc.build(elements)
    
    with open(filename, 'rb') as pdf:
        bot.send_document(chat_id, pdf, caption=f"التقرير الشهري المفصل لجهاز {display_name}")
    os.remove(filename)

@bot.callback_query_handler(func=lambda call: call.data == "pdf_yearly")
def send_yearly_pdf(call):
    bot.answer_callback_query(call.id, "⏳ جاري تجهيز التقرير السنوي...")
    chat_id = call.message.chat.id
    target = user_data.get(chat_id, {}).get("target", "vlan2")
    rows = get_sheet_data()
    
    monthly_dict = get_monthly_totals(rows, target)
    display_name = get_device_display_name(target)
    
    filename = f"yearly_report_{target}.pdf"
    doc = SimpleDocTemplate(filename, pagesize=letter)
    elements = create_pdf_header(f"سنوي مفصل بالشهور ({display_name})", datetime.now().strftime('%Y-%m-%d'))
    
    table_data = [[ar("الشهر (Month)"), ar("استهلاك الشهر (Usage)")]]
    total_mb = 0.0
    month_names = {
        "01": "يناير (January)", "02": "فبراير (February)", "03": "مارس (March)", "04": "أبريل (April)",
        "05": "مايو (May)", "06": "يونيو (June)", "07": "يوليو (July)", "08": "أغسطس (August)",
        "09": "سبتمبر (September)", "10": "أكتوبر (October)", "11": "نوفمبر (November)", "12": "ديسمبر (December)"
    }
    
    for m_code in sorted(monthly_dict.keys()):
        mb = monthly_dict[m_code]
        m_label = month_names.get(m_code, m_code)
        table_data.append([ar(m_label), format_traffic(mb)])
        total_mb += mb
        
    table_data.append([ar("إجمالي السنة (Total)"), format_traffic(total_mb)])
    
    t = Table(table_data, colWidths=[220, 220])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#1A365D")),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('FONTNAME', (0,0), (-1,0), ARABIC_FONT),
        ('FONTNAME', (0,1), (-1,-1), ARABIC_FONT),
        ('BOTTOMPADDING', (0,0), (-1,0), 6),
        ('GRID', (0,0), (-1,-1), 1, colors.HexColor("#CBD5E0"))
    ]))
    
    elements.append(t)
    doc.build(elements)
    
    with open(filename, 'rb') as pdf:
        bot.send_document(chat_id, pdf, caption=f"التقرير السنوي المفصل لجهاز {display_name}")
    os.remove(filename)

# --- تقارير PDF الشاملة لجميع الأجهزة ---

@bot.callback_query_handler(func=lambda call: call.data == "pdf_all_daily")
def send_all_daily_pdf(call):
    bot.answer_callback_query(call.id, "⏳ جاري إعداد التقرير اليومي الشامل...")
    chat_id = call.message.chat.id
    rows = get_sheet_data()
    if not rows:
        return
        
    latest_date = rows[-1].get('Date', '')
    filename = "all_devices_daily.pdf"
    doc = SimpleDocTemplate(filename, pagesize=letter)
    elements = create_pdf_header(f"التقرير اليومي الشامل - تاريخ: {latest_date}", latest_date)
    
    table_data = [[ar("اسم الجهاز (Device)"), ar("استخدام اليوم (Daily Usage)")]]
    
    device_keys = get_all_device_keys(rows)
    for vlan in device_keys:
        daily_dict = get_daily_totals(rows, vlan)
        mb = daily_dict.get(latest_date, 0.0)
        disp_name = get_device_display_name(vlan)
        table_data.append([ar(disp_name), format_traffic(mb)])
        
    t = Table(table_data, colWidths=[220, 220])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#1A365D")),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('FONTNAME', (0,0), (-1,0), ARABIC_FONT),
        ('FONTNAME', (0,1), (-1,-1), ARABIC_FONT),
        ('BOTTOMPADDING', (0,0), (-1,0), 6),
        ('GRID', (0,0), (-1,-1), 1, colors.HexColor("#CBD5E0"))
    ]))
    
    elements.append(t)
    doc.build(elements)
    
    with open(filename, 'rb') as pdf:
        bot.send_document(chat_id, pdf, caption=f"التقرير اليومي الشامل لجميع الأجهزة بتاريخ {latest_date}")
    os.remove(filename)

@bot.callback_query_handler(func=lambda call: call.data.startswith("pdf_all_month_"))
def send_all_monthly_pdf(call):
    bot.answer_callback_query(call.id, "⏳ جاري إعداد التقرير الشهري الشامل...")
    chat_id = call.message.chat.id
    month_code = call.data.split("_")[3]
    rows = get_sheet_data()
    if not rows:
        return
        
    month_rows = [r for r in rows if get_month_num(r.get('Date', '')) == month_code]
    month_names = {
        "01": "يناير", "02": "فبراير", "03": "مارس", "04": "أبريل",
        "05": "مايو", "06": "يونيو", "07": "يوليو", "08": "أغسطس",
        "09": "سبتمبر", "10": "أكتوبر", "11": "نوفمبر", "12": "ديسمبر"
    }
    m_name = month_names.get(month_code, month_code)
    
    filename = f"all_devices_monthly_{month_code}.pdf"
    doc = SimpleDocTemplate(filename, pagesize=letter)
    elements = create_pdf_header(f"التقرير الشهري الشامل - شهر {m_name}", datetime.now().strftime('%Y-%m-%d'))
    
    table_data = [[ar("اسم الجهاز (Device)"), ar("إجمالي استهلاك الشهر (Total Usage)")]]
    
    device_keys = get_all_device_keys(rows)
    for vlan in device_keys:
        d_dict = get_daily_totals(month_rows, vlan)
        tot = sum(d_dict.values())
        disp_name = get_device_display_name(vlan)
        table_data.append([ar(disp_name), format_traffic(tot)])
        
    t = Table(table_data, colWidths=[220, 220])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#1A365D")),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('FONTNAME', (0,0), (-1,0), ARABIC_FONT),
        ('FONTNAME', (0,1), (-1,-1), ARABIC_FONT),
        ('BOTTOMPADDING', (0,0), (-1,0), 6),
        ('GRID', (0,0), (-1,-1), 1, colors.HexColor("#CBD5E0"))
    ]))
    
    elements.append(t)
    doc.build(elements)
    
    with open(filename, 'rb') as pdf:
        bot.send_document(chat_id, pdf, caption=f"التقرير الشهري الشامل لجميع الأجهزة (شهر {m_name})")
    os.remove(filename)

@bot.callback_query_handler(func=lambda call: call.data == "pdf_all_yearly")
def send_all_yearly_pdf(call):
    bot.answer_callback_query(call.id, "⏳ جاري إعداد التقرير السنوي الشامل...")
    chat_id = call.message.chat.id
    rows = get_sheet_data()
    if not rows:
        return
        
    filename = "all_devices_yearly.pdf"
    doc = SimpleDocTemplate(filename, pagesize=letter)
    elements = create_pdf_header("التقرير السنوي الشامل لجميع الأجهزة", datetime.now().strftime('%Y-%m-%d'))
    
    table_data = [[ar("اسم الجهاز (Device)"), ar("إجمالي استهلاك السنة (Total Usage)")]]
    
    device_keys = get_all_device_keys(rows)
    for vlan in device_keys:
        m_dict = get_monthly_totals(rows, vlan)
        tot = sum(m_dict.values())
        disp_name = get_device_display_name(vlan)
        table_data.append([ar(disp_name), format_traffic(tot)])
        
    t = Table(table_data, colWidths=[220, 220])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#1A365D")),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('FONTNAME', (0,0), (-1,0), ARABIC_FONT),
        ('FONTNAME', (0,1), (-1,-1), ARABIC_FONT),
        ('BOTTOMPADDING', (0,0), (-1,0), 6),
        ('GRID', (0,0), (-1,-1), 1, colors.HexColor("#CBD5E0"))
    ]))
    
    elements.append(t)
    doc.build(elements)
    
    with open(filename, 'rb') as pdf:
        bot.send_document(chat_id, pdf, caption="التقرير السنوي الشامل لجميع الأجهزة")
    os.remove(filename)

@bot.callback_query_handler(func=lambda call: call.data == "back_home")
def back_home(call):
    bot.answer_callback_query(call.id)
    show_main_menu(call.message.chat.id, call.message.message_id, edit=True, page=1)

# خادم ويب بسيط لكي تقبل منصة Render البوت وتجعله نشطاً
app = Flask('')

@app.route('/')
def home():
    return "Qanasnet Bot is online and running!"

def run_flask():
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)

if __name__ == "__main__":
    # تشغيل خادم الويب في خلفية منفصلة حتى لا يعطل عمل البوت
    t = threading.Thread(target=run_flask)
    t.start()
    
    print("Qanasnet Pro Bot is running successfully...")
    bot.infinity_polling()
    from flask import Flask
import threading