import { useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import {
  HiOutlineChartBar, HiOutlineCube, HiOutlineCash, HiOutlineDocumentText, HiOutlineClock,
  HiOutlineArrowRight, HiOutlineDownload, HiOutlineMail, HiOutlinePencil, HiOutlineTrash,
  HiOutlinePaperAirplane, HiOutlinePlus, HiOutlineRefresh,
} from 'react-icons/hi';
import { reportCenterAPI, apiError } from '../services/api';
import { can } from '../utils/perms';
import { getCapabilities } from '../utils/posSettings';
import { Button, Card, Field, Input, Select, Badge, Spinner, PageHeader, EmptyState, Modal, Tabs, SwitchRow } from '../components/ui';
import ReportsLog from './Reports';

const CAT_ICONS = { sales: <HiOutlineChartBar />, inventory: <HiOutlineCube />, finance: <HiOutlineCash /> };
const KIND_OPTIONS = [['all', 'كل البضاعة'], ['owned', 'المملوكة'], ['consignment', 'الأمانات']];

const riyadhToday = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Riyadh' });
const shift = (iso, days) => {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
};
function presets() {
  const t = riyadhToday();
  const first = `${t.slice(0, 8)}01`;
  const lastPrevEnd = shift(first, -1);
  return [
    { label: 'اليوم', from: t, to: t },
    { label: 'أمس', from: shift(t, -1), to: shift(t, -1) },
    { label: 'آخر 7 أيام', from: shift(t, -6), to: t },
    { label: 'هذا الشهر', from: first, to: t },
    { label: 'الشهر الماضي', from: `${lastPrevEnd.slice(0, 8)}01`, to: lastPrevEnd },
  ];
}

// ---------------------------------------------------------------- formatting
export function fmtCell(v, type, row) {
  if (v === null || v === undefined || v === '') return '—';
  const t = row && row._pct && type === 'money' ? 'percent' : type;
  const n = Number(v);
  if (t === 'money') return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (t === 'qty') return n.toLocaleString('en-US', { maximumFractionDigits: 3 });
  if (t === 'int') return n.toLocaleString('en-US', { maximumFractionDigits: 0 });
  if (t === 'percent') return `${n.toFixed(1)}%`;
  return String(v);
}
const isNum = (t) => ['money', 'qty', 'int', 'percent'].includes(t);

async function blobError(err, fallback) {
  try {
    const txt = await err.response.data.text();
    return JSON.parse(txt).detail || fallback;
  } catch (e) { return apiError(err, fallback); }
}

function saveBlob(res, fallbackName) {
  const cd = res.headers['content-disposition'] || '';
  const m = cd.match(/filename\*=UTF-8''([^;]+)/);
  const name = m ? decodeURIComponent(m[1]) : fallbackName;
  const url = URL.createObjectURL(res.data);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

// ---------------------------------------------------------------- page
export default function ReportCenter() {
  const [catalog, setCatalog] = useState(null);
  const [options, setOptions] = useState({ locations: [], categories: [], consignors: [] });
  const [tab, setTab] = useState(null);
  const [selected, setSelected] = useState(null);
  const [scheduleFor, setScheduleFor] = useState(null);   // {report_key, params} | schedule row
  const [schedVersion, setSchedVersion] = useState(0);
  const canLog = can('reports');
  const caps = getCapabilities();
  const salesOn = caps.sales_enabled !== false;
  const donationsOn = !!caps.donations_enabled;
  const logLabel = salesOn && donationsOn ? 'الفواتير والتبرعات' : donationsOn ? 'سجل التبرعات' : 'سجل الفواتير';

  useEffect(() => {
    reportCenterAPI.catalog()
      .then(({ data }) => {
        setCatalog(data);
        setTab(data.categories[0]?.key || (canLog ? 'log' : null));
      })
      .catch((err) => {
        if (err.response?.status === 403) { setCatalog({ categories: [] }); setTab(canLog ? 'log' : null); }
        else toast.error(apiError(err, 'تعذّر تحميل التقارير'));
      });
    reportCenterAPI.options().then(({ data }) => setOptions(data)).catch(() => {});
  }, []);

  const reportsByKey = useMemo(() => {
    const m = {};
    (catalog?.categories || []).forEach((c) => c.reports.forEach((r) => { m[r.key] = { ...r, category: c.key }; }));
    return m;
  }, [catalog]);

  if (!catalog) return <div className="flex justify-center py-20"><Spinner size={36} className="text-bayan-green" /></div>;

  const tabs = [
    ...catalog.categories.map((c) => ({ value: c.key, label: c.label, icon: CAT_ICONS[c.key] })),
    ...(canLog ? [{ value: 'log', label: logLabel, icon: <HiOutlineDocumentText /> }] : []),
    ...(catalog.categories.length ? [{ value: 'schedules', label: 'التقارير المجدولة', icon: <HiOutlineClock /> }] : []),
  ];
  const cat = catalog.categories.find((c) => c.key === tab);

  return (
    <div className="space-y-5">
      <PageHeader title="التقارير" subtitle="تقارير المبيعات والمخزون والمالية، مع التصدير والإرسال المجدول"
        icon={<HiOutlineChartBar />} />
      <div className="overflow-x-auto">
        <Tabs value={tab} onChange={(v) => { setTab(v); setSelected(null); }} tabs={tabs} />
      </div>

      {cat && !selected && (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {cat.reports.map((r) => (
            <button key={r.key} onClick={() => setSelected(r.key)}
              className="text-right bg-white rounded-2xl border border-gray-100 shadow-card p-5 hover:border-bayan-green/50 hover:shadow-md transition-all pressable">
              <div className="flex items-center gap-2 mb-1">
                <Badge tone="indigo">{r.code}</Badge>
                <span className="font-bold text-gray-800">{r.title}</span>
              </div>
              <p className="text-sm text-gray-500">{r.description}</p>
            </button>
          ))}
        </div>
      )}

      {cat && selected && (
        <ReportViewer key={selected} report={reportsByKey[selected]} options={options}
          emailEnabled={catalog.email_enabled}
          onBack={() => setSelected(null)}
          onSchedule={(params) => setScheduleFor({ report_key: selected, params })} />
      )}

      {tab === 'log' && <ReportsLog embedded />}

      {tab === 'schedules' && (
        <Schedules catalog={catalog} reportsByKey={reportsByKey} version={schedVersion}
          onEdit={(s) => setScheduleFor(s)} onNew={() => setScheduleFor({ report_key: '', params: {} })} />
      )}

      {scheduleFor && (
        <ScheduleModal initial={scheduleFor} catalog={catalog} reportsByKey={reportsByKey} options={options}
          onClose={() => setScheduleFor(null)}
          onSaved={() => { setScheduleFor(null); setSchedVersion((v) => v + 1); setTab('schedules'); setSelected(null); }} />
      )}
    </div>
  );
}

// ---------------------------------------------------------------- one report
function ReportViewer({ report, options, onBack, onSchedule, emailEnabled }) {
  const today = riyadhToday();
  const f = new Set(report.filters);
  const [params, setParams] = useState({
    date_from: `${today.slice(0, 8)}01`, date_to: today, as_of: today,
    location_id: '', category_id: '', consignor_id: '', kind: 'all', metric: 'value', limit: 10,
  });
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState('');
  const [sort, setSort] = useState({});

  const query = useMemo(() => {
    const q = {};
    if (f.has('period')) { q.date_from = params.date_from; q.date_to = params.date_to; }
    if (f.has('as_of')) q.as_of = params.as_of;
    ['location_id', 'category_id', 'consignor_id'].forEach((k) => {
      const fk = k.replace('_id', '');
      if (f.has(fk) && params[k]) q[k] = params[k];
    });
    if (f.has('kind') && params.kind !== 'all') q.kind = params.kind;
    if (f.has('metric')) q.metric = params.metric;
    if (f.has('limit')) q.limit = params.limit;
    return q;
  }, [params, report.key]);

  useEffect(() => {
    let live = true;
    setLoading(true);
    const t = setTimeout(() => {
      reportCenterAPI.run(report.key, query)
        .then(({ data: d }) => { if (live) setData(d); })
        .catch((err) => { if (live) toast.error(apiError(err, 'تعذّر تحميل التقرير')); })
        .finally(() => { if (live) setLoading(false); });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [query]);

  const set = (k) => (e) => setParams((p) => ({ ...p, [k]: e.target ? e.target.value : e }));

  const download = async (format) => {
    setBusy(format);
    try {
      const res = await reportCenterAPI.exportFile(report.key, query, format);
      saveBlob(res, `${report.code}.${format}`);
    } catch (err) {
      toast.error(await blobError(err, 'تعذّر إنشاء الملف'));
    } finally { setBusy(''); }
  };

  const scheduleParams = () => {
    const { date_from, date_to, as_of, ...rest } = query;   // dates come from the schedule's period
    return rest;
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Button variant="ghost" size="sm" onClick={onBack} icon={<HiOutlineArrowRight />}>كل التقارير</Button>
          <Badge tone="indigo">{report.code}</Badge>
          <h2 className="text-xl font-bold text-gray-800">{report.title}</h2>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" loading={busy === 'xlsx'} onClick={() => download('xlsx')}
            icon={<HiOutlineDownload />}>Excel</Button>
          <Button variant="outline" size="sm" loading={busy === 'pdf'} onClick={() => download('pdf')}
            icon={<HiOutlineDownload />}>PDF</Button>
          <Button size="sm" onClick={() => onSchedule(scheduleParams())} icon={<HiOutlineMail />}
            title={emailEnabled ? '' : 'البريد غير مُعدّ في الخادم بعد'}>جدولة الإرسال</Button>
        </div>
      </div>

      <Card className="!p-4">
        <div className="flex flex-wrap items-end gap-3">
          {f.has('period') && (
            <>
              <Field label="من"><Input type="date" value={params.date_from} onChange={set('date_from')} className="!min-h-[42px] w-40" /></Field>
              <Field label="إلى"><Input type="date" value={params.date_to} onChange={set('date_to')} className="!min-h-[42px] w-40" /></Field>
              <div className="flex flex-wrap gap-1 pb-1">
                {presets().map((p) => (
                  <button key={p.label} onClick={() => setParams((x) => ({ ...x, date_from: p.from, date_to: p.to }))}
                    className={`text-xs px-3 py-1.5 rounded-full border ${params.date_from === p.from && params.date_to === p.to
                      ? 'bg-bayan-green text-white border-bayan-green' : 'border-gray-200 text-gray-600 hover:bg-gray-50'}`}>
                    {p.label}
                  </button>
                ))}
              </div>
            </>
          )}
          {f.has('as_of') && (
            <Field label="الرصيد في"><Input type="date" value={params.as_of} max={today} onChange={set('as_of')} className="!min-h-[42px] w-40" /></Field>
          )}
          {f.has('location') && options.locations.length > 1 && (
            <Field label="الفرع">
              <Select value={params.location_id} onChange={set('location_id')} className="!min-h-[42px] w-40">
                <option value="">كل الفروع</option>
                {options.locations.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </Select>
            </Field>
          )}
          {f.has('category') && (
            <Field label="الفئة">
              <Select value={params.category_id} onChange={set('category_id')} className="!min-h-[42px] w-44">
                <option value="">كل الفئات</option>
                {options.categories.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </Select>
            </Field>
          )}
          {f.has('consignor') && (
            <Field label="مورّد الأمانات">
              <Select value={params.consignor_id} onChange={set('consignor_id')} className="!min-h-[42px] w-48">
                <option value="">الكل</option>
                {options.consignors.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </Select>
            </Field>
          )}
          {f.has('kind') && (
            <Field label="البضاعة">
              <Select value={params.kind} onChange={set('kind')} className="!min-h-[42px] w-36">
                {KIND_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </Select>
            </Field>
          )}
          {f.has('metric') && (
            <Field label="الترتيب حسب">
              <Select value={params.metric} onChange={set('metric')} className="!min-h-[42px] w-32">
                <option value="value">القيمة</option>
                <option value="qty">الكمية</option>
              </Select>
            </Field>
          )}
          {f.has('limit') && (
            <Field label="العدد">
              <Select value={params.limit} onChange={set('limit')} className="!min-h-[42px] w-24">
                {[5, 10, 20, 50].map((n) => <option key={n} value={n}>{n}</option>)}
              </Select>
            </Field>
          )}
          {loading && <Spinner className="text-bayan-green mb-3" />}
        </div>
      </Card>

      {data && (
        <div className={`space-y-4 transition-opacity ${loading ? 'opacity-60' : ''}`}>
          {(data.filters || []).length > 0 && (
            <div className="flex flex-wrap gap-2">
              {data.filters.map((x) => <span key={x} className="text-xs bg-gray-100 text-gray-600 rounded-full px-3 py-1">{x}</span>)}
            </div>
          )}
          {(data.summary || []).length > 0 && (
            <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-3">
              {data.summary.map((s) => (
                <div key={s.label} className="bg-white rounded-xl border border-gray-100 border-t-4 border-t-bayan-gold p-3 shadow-card">
                  <p className="text-xs text-gray-500">{s.label}</p>
                  <p className="text-xl font-bold text-gray-800 mt-1" dir="ltr" style={{ textAlign: 'right' }}>{fmtCell(s.value, s.type)}</p>
                </div>
              ))}
            </div>
          )}
          {data.sections.map((sec, i) => (
            <SectionTable key={i} sec={sec} sort={sort[i]} onSort={(s) => setSort((x) => ({ ...x, [i]: s }))} />
          ))}
          {(data.notes || []).length > 0 && (
            <ul className="text-xs text-gray-500 list-disc pr-5 space-y-1">
              {data.notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function SectionTable({ sec, sort, onSort }) {
  const rows = useMemo(() => {
    if (!sort) return sec.rows;
    const { key, dir } = sort;
    return [...sec.rows].sort((a, b) => {
      const x = a[key]; const y = b[key];
      if (typeof x === 'number' || typeof y === 'number') return ((x ?? -Infinity) - (y ?? -Infinity)) * dir;
      return String(x ?? '').localeCompare(String(y ?? ''), 'ar') * dir;
    });
  }, [sec.rows, sort]);
  return (
    <Card padded={false} className="overflow-hidden">
      {sec.title && <div className="px-4 py-3 font-bold text-gray-700 border-b border-gray-100">{sec.title}</div>}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-bayan-green text-white">
              {sec.columns.map((c) => (
                <th key={c.key} onClick={() => onSort({ key: c.key, dir: sort?.key === c.key ? -sort.dir : (isNum(c.type) ? -1 : 1) })}
                  className={`px-3 py-2.5 font-medium whitespace-nowrap cursor-pointer select-none ${isNum(c.type) ? 'text-left' : 'text-right'}`}>
                  {c.label}{sort?.key === c.key ? (sort.dir > 0 ? ' ▲' : ' ▼') : ''}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr><td colSpan={sec.columns.length} className="text-center text-gray-400 py-10">لا توجد بيانات في هذه الفترة</td></tr>
            )}
            {rows.map((r, j) => (
              <tr key={j} className={`border-b border-gray-50 hover:bg-gray-50 ${r._bold ? 'font-bold' : ''}`}>
                {sec.columns.map((c) => (
                  <td key={c.key} className={`px-3 py-2 ${isNum(c.type) ? 'text-left tabular-nums whitespace-nowrap' : ''}`}
                    dir={isNum(c.type) ? 'ltr' : undefined}>
                    {fmtCell(r[c.key], c.type, r)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
          {sec.totals && (
            <tfoot>
              <tr className="bg-bayan-light/40 font-bold border-t-2 border-bayan-green">
                {sec.columns.map((c) => (
                  <td key={c.key} className={`px-3 py-2.5 ${isNum(c.type) ? 'text-left tabular-nums whitespace-nowrap' : ''}`}
                    dir={isNum(c.type) ? 'ltr' : undefined}>
                    {sec.totals[c.key] === undefined || sec.totals[c.key] === null ? '' : fmtCell(sec.totals[c.key], c.type)}
                  </td>
                ))}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- schedules
const STATUS = { sent: ['green', 'أُرسل'], failed: ['red', 'فشل'], skipped: ['amber', 'متوقف'] };
const fmtTs = (iso) => (iso ? new Date(iso).toLocaleString('ar-SA-u-nu-latn', {
  timeZone: 'Asia/Riyadh', dateStyle: 'medium', timeStyle: 'short' }) : '—');

function Schedules({ catalog, version, onEdit, onNew }) {
  const [rows, setRows] = useState(null);
  const [busy, setBusy] = useState(null);
  const load = () => reportCenterAPI.schedules().then(({ data }) => setRows(data))
    .catch((err) => toast.error(apiError(err, 'تعذّر تحميل الجدولة')));
  useEffect(() => { load(); }, [version]);

  const sendNow = async (s) => {
    setBusy(s.id);
    try {
      await reportCenterAPI.sendNow(s.id);
      toast.success(`أُرسل إلى ${s.recipients.join('، ')}`);
    } catch (err) { toast.error(apiError(err, 'تعذّر الإرسال')); }
    finally { setBusy(null); load(); }
  };
  const remove = async (s) => {
    if (!window.confirm(`حذف الجدولة «${s.name}»؟`)) return;
    try { await reportCenterAPI.deleteSchedule(s.id); load(); } catch (err) { toast.error(apiError(err, 'تعذّر الحذف')); }
  };
  const toggle = async (s) => {
    try {
      await reportCenterAPI.updateSchedule(s.id, { ...s, is_active: !s.is_active });
      load();
    } catch (err) { toast.error(apiError(err, 'تعذّر الحفظ')); }
  };

  return (
    <div className="space-y-4">
      {!catalog.email_enabled && (
        <div className="bg-amber-50 border border-amber-200 text-amber-800 rounded-xl p-3 text-sm">
          البريد (SMTP) غير مُعدّ في الخادم بعد، فلن تُرسل التقارير المجدولة حتى يُضبط. يمكن إنشاء الجدولة الآن.
        </div>
      )}
      <div className="flex justify-between items-center">
        <p className="text-sm text-gray-500">تُرسل التقارير بالبريد في موعدها بصيغة PDF أو Excel على ورق المنشأة الرسمي.</p>
        <Button size="sm" onClick={onNew} icon={<HiOutlinePlus />}>جدولة جديدة</Button>
      </div>
      {rows === null ? <div className="flex justify-center py-10"><Spinner className="text-bayan-green" /></div>
        : rows.length === 0 ? (
          <Card><EmptyState icon={<HiOutlineClock />} title="لا توجد تقارير مجدولة"
            subtitle="افتح أي تقرير واضغط «جدولة الإرسال»، أو أنشئ جدولة جديدة من هنا." /></Card>
        ) : (
          <Card padded={false} className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="bg-gray-50 text-gray-600">
                {['الاسم', 'التقرير', 'الموعد', 'الصيغة', 'المستلمون', 'آخر إرسال', 'الإرسال القادم', ''].map((h) =>
                  <th key={h} className="px-3 py-2.5 text-right font-medium whitespace-nowrap">{h}</th>)}
              </tr></thead>
              <tbody>
                {rows.map((s) => (
                  <tr key={s.id} className={`border-t border-gray-100 ${s.is_active ? '' : 'opacity-60'}`}>
                    <td className="px-3 py-2 font-medium">{s.name}{!s.is_active && <Badge className="mr-2">موقوفة</Badge>}</td>
                    <td className="px-3 py-2 whitespace-nowrap"><Badge tone="indigo">{s.report_code}</Badge> {s.report_title}</td>
                    <td className="px-3 py-2">{s.description}</td>
                    <td className="px-3 py-2 whitespace-nowrap">{catalog.formats?.[s.formats] || s.formats}</td>
                    <td className="px-3 py-2 text-xs" dir="ltr">{s.recipients.join(', ')}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {s.last_status ? <Badge tone={STATUS[s.last_status]?.[0]}>{STATUS[s.last_status]?.[1]}</Badge> : '—'}
                      {s.last_run_at && <div className="text-xs text-gray-400 mt-1">{fmtTs(s.last_run_at)}</div>}
                      {s.last_error && <div className="text-xs text-red-500 mt-1 max-w-[220px]">{s.last_error}</div>}
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap text-xs">{s.is_active ? fmtTs(s.next_run_at) : '—'}</td>
                    <td className="px-3 py-2">
                      <div className="flex gap-1 justify-end">
                        <Button size="sm" variant="ghost" title="إرسال الآن" loading={busy === s.id}
                          onClick={() => sendNow(s)} icon={<HiOutlinePaperAirplane className="rotate-[-90deg]" />} />
                        <Button size="sm" variant="ghost" title={s.is_active ? 'إيقاف' : 'تفعيل'} onClick={() => toggle(s)}
                          icon={<HiOutlineRefresh />} />
                        <Button size="sm" variant="ghost" title="تعديل" onClick={() => onEdit(s)} icon={<HiOutlinePencil />} />
                        <Button size="sm" variant="danger" title="حذف" onClick={() => remove(s)} icon={<HiOutlineTrash />} />
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
    </div>
  );
}

const PARAM_LABELS = { location_id: 'الفرع', category_id: 'الفئة', consignor_id: 'المورّد', kind: 'البضاعة',
  metric: 'الترتيب', limit: 'العدد' };
function paramText(k, v, options) {
  const pick = (list) => (list || []).find((o) => String(o.id) === String(v))?.name || v;
  if (k === 'location_id') return pick(options.locations);
  if (k === 'category_id') return pick(options.categories);
  if (k === 'consignor_id') return pick(options.consignors);
  if (k === 'kind') return Object.fromEntries(KIND_OPTIONS)[v] || v;
  if (k === 'metric') return v === 'qty' ? 'الكمية' : 'القيمة';
  return v;
}

function ScheduleModal({ initial, catalog, reportsByKey, options, onClose, onSaved }) {
  const editing = !!initial.id;
  const [form, setForm] = useState({
    name: initial.name || '', report_key: initial.report_key || '', params: initial.params || {},
    period: initial.period || (reportsByKey[initial.report_key]?.category === 'finance' ? 'last_month' : 'yesterday'),
    frequency: initial.frequency || 'daily', weekday: initial.weekday ?? 6, month_day: initial.month_day ?? 1,
    send_hour: initial.send_hour ?? 7, formats: initial.formats || 'pdf',
    recipients: (initial.recipients || []).join('\n'), is_active: initial.is_active ?? true,
  });
  const [saving, setSaving] = useState(false);
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target ? e.target.value : e }));
  const rep = reportsByKey[form.report_key];
  const usesPeriod = rep && rep.filters.includes('period');
  const filters = Object.entries(form.params || {});

  const save = async () => {
    setSaving(true);
    const body = {
      ...form, send_hour: Number(form.send_hour), weekday: Number(form.weekday), month_day: Number(form.month_day),
      recipients: form.recipients.split(/[\s,؛;،]+/).map((x) => x.trim()).filter(Boolean),
    };
    try {
      if (editing) await reportCenterAPI.updateSchedule(initial.id, body);
      else await reportCenterAPI.createSchedule(body);
      toast.success('حُفظت الجدولة');
      onSaved();
    } catch (err) { toast.error(apiError(err, 'تعذّر الحفظ')); } finally { setSaving(false); }
  };

  return (
    <Modal title={editing ? 'تعديل الجدولة' : 'جدولة إرسال تقرير'} size="lg" onClose={onClose}
      footer={<>
        <Button variant="secondary" onClick={onClose}>إلغاء</Button>
        <Button onClick={save} loading={saving}>حفظ</Button>
      </>}>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <Field label="التقرير">
          <Select value={form.report_key} onChange={(e) => setForm((f) => ({ ...f, report_key: e.target.value, params: {} }))}>
            <option value="">— اختر —</option>
            {catalog.categories.map((c) => (
              <optgroup key={c.key} label={c.label}>
                {c.reports.map((r) => <option key={r.key} value={r.key}>{r.code} {r.title}</option>)}
              </optgroup>
            ))}
          </Select>
        </Field>
        <Field label="اسم الجدولة" hint="اختياري، الافتراضي اسم التقرير">
          <Input value={form.name} onChange={set('name')} placeholder={rep?.title || ''} />
        </Field>
        <Field label="التكرار">
          <Select value={form.frequency} onChange={set('frequency')}>
            {Object.entries(catalog.frequencies).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </Select>
        </Field>
        {form.frequency === 'weekly' && (
          <Field label="اليوم">
            <Select value={form.weekday} onChange={set('weekday')}>
              {catalog.weekdays.map((d, i) => <option key={i} value={i}>{d}</option>)}
            </Select>
          </Field>
        )}
        {form.frequency === 'monthly' && (
          <Field label="يوم الشهر">
            <Select value={form.month_day} onChange={set('month_day')}>
              {Array.from({ length: 28 }, (_, i) => i + 1).map((d) => <option key={d} value={d}>{d}</option>)}
            </Select>
          </Field>
        )}
        <Field label="ساعة الإرسال (بتوقيت الرياض)">
          <Select value={form.send_hour} onChange={set('send_hour')}>
            {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, '0')}:00</option>)}
          </Select>
        </Field>
        {usesPeriod && (
          <Field label="فترة التقرير">
            <Select value={form.period} onChange={set('period')}>
              {Object.entries(catalog.periods).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </Select>
          </Field>
        )}
        <Field label="الصيغة">
          <Select value={form.formats} onChange={set('formats')}>
            {Object.entries(catalog.formats).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </Select>
        </Field>
        <div className="sm:col-span-2">
          <Field label="المستلمون" hint="بريد في كل سطر (حتى 10)">
            <textarea dir="ltr" rows={3} value={form.recipients} onChange={set('recipients')}
              className="w-full px-4 py-3 rounded-xl border border-gray-300 text-sm outline-none focus:border-bayan-green"
              placeholder="finance@example.com" />
          </Field>
        </div>
        {filters.length > 0 && (
          <div className="sm:col-span-2 text-xs text-gray-500">
            عوامل التصفية المحفوظة من شاشة التقرير:{' '}
            {filters.map(([k, v]) => `${PARAM_LABELS[k] || k}: ${paramText(k, v, options)}`).join('، ')}
          </div>
        )}
        <div className="sm:col-span-2">
          <SwitchRow checked={form.is_active} onChange={(v) => setForm((f) => ({ ...f, is_active: v }))}
            title="الجدولة مفعّلة" hint="يُرسل التقرير تلقائياً في موعده" />
        </div>
      </div>
    </Modal>
  );
}
