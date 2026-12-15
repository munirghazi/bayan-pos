import { useState, useEffect } from 'react';
import { consignmentAPI, productsAPI, suppliersAPI, apiError } from '../services/api';
import { SarIcon } from '../components/SarIcon';
import toast from 'react-hot-toast';
import { HiOutlineArchive, HiOutlinePlus, HiOutlineTrash, HiOutlineDocumentText, HiOutlineCash, HiOutlinePrinter, HiOutlineCog, HiOutlinePencil, HiOutlineDocumentDownload, HiOutlineUpload, HiOutlineRefresh } from 'react-icons/hi';
import { downloadReportPDF, money, neg, ltr } from '../utils/reportPDF';
import PrintLabelsModal from '../components/PrintLabelsModal';
import { Button, EmptyState } from '../components/ui';


function groupByConsignor(items) {
  const map = {};
  (items || []).forEach((l) => {
    const key = l.consignor_name || 'بدون مودِع';
    (map[key] = map[key] || []).push(l);
  });
  return Object.entries(map).sort((a, b) => a[0].localeCompare(b[0], 'ar'));
}

export default function Consignment({ embedded = false }) {
  const [report, setReport] = useState([]);
  const [consignors, setConsignors] = useState([]);
  const [products, setProducts] = useState([]);
  const [suppliers, setSuppliers] = useState([]);
  const [showConsignor, setShowConsignor] = useState(false);
  const [editConsignor, setEditConsignor] = useState(null);
  const [showImport, setShowImport] = useState(false);
  const [showPrices, setShowPrices] = useState(false);
  const [priceLot, setPriceLot] = useState(null);
  const [showIntake, setShowIntake] = useState(false);
  const [statementFor, setStatementFor] = useState(null);
  const [printItems, setPrintItems] = useState(null);
  const [aging, setAging] = useState([]);
  const [stock, setStock] = useState([]);

  const load = () => {
    consignmentAPI.getReport().then(({ data }) => setReport(data)).catch(() => {});
    consignmentAPI.getConsignors().then(({ data }) => setConsignors(data)).catch(() => {});
    consignmentAPI.getAging().then(({ data }) => setAging(data)).catch(() => {});
    consignmentAPI.getStock().then(({ data }) => setStock(data)).catch(() => {});
  };

  const removeConsignor = async (r) => {
    if (!window.confirm(`حذف «${r.name}»؟ يُسمح فقط بمورّد بلا أصناف ولا حركات.`)) return;
    try {
      await consignmentAPI.deleteConsignor(r.consignor_id);
      toast.success('تم الحذف');
      load();
    } catch (e) { toast.error(apiError(e, 'تعذر الحذف')); }
  };

  const returnLot = async (lot) => {
    const input = window.prompt(`كمية الإرجاع للمودِع (المتاح: ${lot.qty_remaining})`, String(lot.qty_remaining));
    if (input == null) return;
    const qty = parseFloat(input);
    if (isNaN(qty) || qty <= 0) return;
    try {
      await consignmentAPI.returnItem({ consignment_item_id: lot.id, qty });
      toast.success('تم تسجيل الإرجاع');
      load();
    } catch (e) { toast.error(apiError(e, 'تعذر الإرجاع')); }
  };
  useEffect(() => {
    load();
    productsAPI.getAll().then(({ data }) => setProducts(data)).catch(() => {});
    suppliersAPI.getAll().then(({ data }) => setSuppliers(data)).catch(() => {});
  }, []);

  const balanceOf = (cid) => {
    const r = report.find((x) => x.consignor_id === cid);
    return r ? r.balance : 0;
  };

  return (
    <div className={embedded ? 'space-y-5' : 'max-w-5xl mx-auto space-y-6'}>
      <div className="flex items-center justify-between">
        {embedded ? <div /> : (
          <h1 className="text-2xl font-bold text-gray-800 flex items-center gap-2">
            <HiOutlineArchive className="text-bayan-green" /> الأمانات (Consignment)
          </h1>
        )}
        <div className="flex gap-2">
          <Button variant="secondary" size="sm" icon={<HiOutlinePlus />} onClick={() => setShowConsignor(true)}>مورّد أمانات جديد</Button>
          <Button variant="secondary" size="sm" icon={<HiOutlineUpload />} onClick={() => setShowImport(true)}>استيراد من أودو</Button>
          <Button variant="secondary" size="sm" icon={<HiOutlineRefresh />} onClick={() => setShowPrices(true)}>تحديث الأسعار من أودو</Button>
          <Button variant="primary" size="sm" icon={<HiOutlineArchive />} onClick={() => setShowIntake(true)}>استلام أمانة</Button>
        </div>
      </div>

      {aging.length > 0 && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl p-4">
          <p className="font-bold text-amber-800 mb-2">أصناف تجاوزت مدة الإرجاع ({aging.length})</p>
          <div className="space-y-1">
            {aging.map((a) => (
              <div key={a.id} className="flex items-center justify-between text-sm">
                <span className="text-amber-800">{a.product_name} — {a.consignor_name} · متبقٍ {a.qty_remaining} · {a.days_on_hand} يوم</span>
                <button onClick={() => returnLot(a)} className="text-xs bg-amber-100 hover:bg-amber-200 text-amber-700 px-2 py-1 rounded">إرجاع</button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Summary report */}
      <div className="bg-white rounded-xl border p-6">
        <h2 className="font-bold text-gray-800 mb-3">موردو الأمانات</h2>
        {report.length === 0 ? (
          <p className="text-gray-400 text-sm">لا يوجد موردو أمانات بعد. أضف المورّد أولاً ثم «استلام أمانة».</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-gray-500 border-b">
                  <th className="py-2 text-right">المورّد</th>
                  <th className="text-right">الضريبة</th>
                  <th className="text-right">المخزون بسعر البيع</th>
                  <th className="text-right">بسعر المورّد</th>
                  <th className="text-right">مستحق</th>
                  <th className="text-right">مدفوع</th>
                  <th className="text-right">الرصيد</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {report.map((r) => (
                  <tr key={r.consignor_id} className="border-b last:border-0">
                    <td className="py-2 font-medium text-gray-800">{r.name}
                      <span className="block text-[11px] font-normal text-gray-400">{r.default_pricing_model === 'fixed' ? 'سعر ثابت' : 'نسبة من السعر'}</span></td>
                    <td><span className={`text-[11px] px-1.5 py-0.5 rounded ${r.vat_registered ? 'bg-blue-50 text-blue-700' : 'bg-gray-100 text-gray-500'}`}>{r.vat_registered ? 'مسجل' : 'غير مسجل'}</span></td>
                    <td>{r.on_hand_value.toFixed(2)}</td>
                    <td>{(r.on_hand_supplier_value ?? 0).toFixed(2)}</td>
                    <td>{r.accrued.toFixed(2)}</td>
                    <td>{r.paid.toFixed(2)}</td>
                    <td className={r.balance > 0 ? 'font-bold text-amber-600' : 'text-gray-600'}>{r.balance.toFixed(2)}</td>
                    <td className="text-left whitespace-nowrap">
                      <button onClick={() => setEditConsignor(consignors.find((c) => c.id === r.consignor_id))}
                        className="text-xs bg-slate-100 hover:bg-slate-200 text-slate-700 px-2 py-1 rounded inline-flex items-center gap-1 ml-1">
                        <HiOutlinePencil /> تعديل
                      </button>
                      {r.on_hand_value === 0 && r.accrued === 0 && r.paid === 0 && (
                        <button onClick={() => removeConsignor(r)} title="حذف (لا أصناف ولا حركات)"
                          className="text-xs bg-red-50 hover:bg-red-100 text-red-600 px-2 py-1 rounded inline-flex items-center gap-1 ml-1">
                          <HiOutlineTrash /> حذف
                        </button>
                      )}
                      <button onClick={() => setStatementFor(r.consignor_id)}
                        className="text-xs bg-slate-100 hover:bg-slate-200 text-slate-700 px-2 py-1 rounded inline-flex items-center gap-1">
                        <HiOutlineDocumentText /> كشف حساب
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Consigned items — grouped by provider, shown as cards (matches Products) */}
      {stock.length > 0 && groupByConsignor(stock).map(([provider, lots]) => (
        <div key={provider} className="space-y-3">
          <div className="flex items-center gap-3">
            <h3 className="text-xl font-extrabold text-gray-800 whitespace-nowrap">{provider}</h3>
            <span className="text-sm font-medium text-bayan-green bg-bayan-light px-2.5 py-0.5 rounded-full">{lots.length}</span>
            <div className="flex-1 h-px bg-gray-200" />
            <Button variant="secondary" size="sm" icon={<HiOutlinePrinter />}
              onClick={() => setPrintItems(lots.map((l) => ({ name: l.product_name, barcode: l.barcode, price: l.unit_price, qty: Math.max(1, Math.round(l.qty_remaining || 1)) })))}>
              طباعة ملصقات
            </Button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {lots.map((lot) => (
              <div key={lot.id} className="bg-white rounded-2xl border border-gray-100 shadow-card overflow-hidden">
                <div className="w-full h-32 bg-gray-50 flex items-center justify-center">
                  <HiOutlineArchive className="text-4xl text-gray-300" />
                </div>
                <div className="p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h4 className="font-bold text-gray-800 truncate">{lot.product_name}</h4>
                      <p className="text-xs text-gray-400 font-mono mt-0.5" dir="ltr">{lot.barcode}</p>
                      <p className="text-[11px] text-gray-500 mt-0.5">
                        {lot.pricing_model === 'fixed' ? `للمورّد ${Number(lot.supplier_price).toFixed(2)} ثابت` : `للمورّد ${Number(lot.supplier_unit_net).toFixed(2)} (نسبة المتجر ${lot.commission_percent}%)`}
                      </p>
                    </div>
                    <p className="font-bold text-bayan-green text-lg whitespace-nowrap">{Number(lot.unit_price).toFixed(2)} <SarIcon size={15} /></p>
                  </div>
                  <div className="flex items-center justify-between mt-3">
                    <span className="text-sm text-gray-500">متبقٍ: <span className="font-bold text-gray-700">{lot.qty_remaining}</span></span>
                    <div className="flex items-center gap-1">
                      <button onClick={() => setPrintItems([{ name: lot.product_name, barcode: lot.barcode, price: lot.unit_price, qty: Math.max(1, Math.round(lot.qty_remaining || 1)) }])}
                        className="w-9 h-9 flex items-center justify-center text-gray-600 hover:bg-gray-100 rounded-lg" title="طباعة ملصق"><HiOutlinePrinter /></button>
                      <button onClick={() => setPriceLot(lot)}
                        className="w-9 h-9 flex items-center justify-center text-gray-600 hover:bg-gray-100 rounded-lg" title="تعديل سعر البيع"><HiOutlinePencil /></button>
                      <button onClick={() => returnLot(lot)}
                        className="text-xs bg-red-50 hover:bg-red-100 text-red-600 px-3 py-2 rounded-lg">إرجاع للمودِع</button>
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}

      {showConsignor && (
        <ConsignorModal suppliers={suppliers} onClose={() => setShowConsignor(false)}
          onSaved={() => { setShowConsignor(false); load(); }} />
      )}
      {editConsignor && (
        <ConsignorModal suppliers={suppliers} consignor={editConsignor} onClose={() => setEditConsignor(null)}
          onSaved={() => { setEditConsignor(null); load(); }} />
      )}
      {showIntake && (
        <IntakeModal consignors={consignors} products={products}
          onClose={() => setShowIntake(false)} onSaved={() => { setShowIntake(false); load(); }}
          onPrint={(rows) => setPrintItems(rows)} />
      )}
      {showImport && (
        <ImportModal consignors={consignors} onClose={() => { setShowImport(false); load(); }}
          onPrint={(rows) => setPrintItems(rows)} />
      )}
      {priceLot && (
        <PriceModal lot={priceLot} onClose={() => setPriceLot(null)}
          onSaved={() => { setPriceLot(null); load(); }} onPrint={(rows) => setPrintItems(rows)} />
      )}
      {showPrices && (
        <OdooPricesModal onClose={() => { setShowPrices(false); load(); }} onPrint={(rows) => setPrintItems(rows)} />
      )}
      {statementFor && (
        <StatementModal consignorId={statementFor} onClose={() => setStatementFor(null)}
          onPaid={load} />
      )}
      {printItems && (
        <PrintLabelsModal items={printItems} onClose={() => setPrintItems(null)} />
      )}
    </div>
  );
}

const MODEL_LABEL = { percent: 'نسبة من سعر البيع قبل الضريبة', fixed: 'سعر ثابت للمورّد' };
const n2 = (v) => Number(v || 0).toFixed(2);

function ConsignorModal({ suppliers, consignor, onClose, onSaved }) {
  const editing = !!consignor;
  const [form, setForm] = useState(editing ? {
    name: consignor.name || '', phone: consignor.phone || '', email: consignor.email || '', supplier_id: '',
    vat_registered: consignor.vat_registered ? 'yes' : 'no', vat_number: consignor.vat_number || '',
    registration_type: consignor.registration_type || 'cr',
    default_pricing_model: consignor.default_pricing_model || 'percent',
    default_commission_percent: String(consignor.default_commission_percent ?? ''),
    return_period_days: consignor.return_period_days ?? '', payout_terms: consignor.payout_terms || '',
    odoo_name: consignor.odoo_name || '',
  } : { name: '', phone: '', email: '', supplier_id: '', vat_registered: 'no', vat_number: '', registration_type: 'cr',
    default_pricing_model: 'percent', default_commission_percent: '', return_period_days: '', payout_terms: '', odoo_name: '' });
  const set = (k) => (v) => setForm({ ...form, [k]: v });
  const linked = !editing && form.supplier_id;
  const [saving, setSaving] = useState(false);
  const save = async () => {
    if (saving) return;
    if (!form.name.trim() && !linked) { toast.error('الاسم مطلوب'); return; }
    if (!linked && form.vat_registered === 'yes' && !/^3\d{13}3$/.test(form.vat_number.trim())) {
      toast.error('الرقم الضريبي: 15 رقماً يبدأ وينتهي بالرقم 3'); return;
    }
    const body = {
      name: form.name.trim() || null, phone: form.phone || null, email: form.email || null,
      default_pricing_model: form.default_pricing_model,
      default_commission_percent: parseFloat(form.default_commission_percent || 0),
      return_period_days: form.return_period_days !== '' ? parseInt(form.return_period_days) : null,
      payout_terms: form.payout_terms || null,
      odoo_name: (form.odoo_name || '').trim() || null,
    };
    if (linked) body.supplier_id = parseInt(form.supplier_id);
    else Object.assign(body, {
      vat_registered: form.vat_registered === 'yes',
      vat_number: form.vat_registered === 'yes' ? form.vat_number.trim() : null,
      registration_type: form.registration_type,
    });
    setSaving(true);
    try {
      if (editing) await consignmentAPI.updateConsignor(consignor.id, body);
      else await consignmentAPI.createConsignor(body);
      toast.success(editing ? 'تم حفظ بيانات المورّد' : 'تمت إضافة المورّد');
      onSaved();
    } catch (e) { toast.error(apiError(e, 'تعذر الحفظ')); setSaving(false); }
  };
  return (
    <Modal title={editing ? `تعديل «${consignor.name}»` : 'مورّد أمانات جديد'} wide onClose={onClose}>
      <Field label="الاسم" value={form.name} onChange={set('name')} />
      <div className="grid grid-cols-2 gap-3">
        <Field label="الجوال" value={form.phone} onChange={set('phone')} ltr />
        <Field label="البريد" value={form.email} onChange={set('email')} ltr />
      </div>
      {!editing && (
        <div className="mt-3">
          <label className="text-sm text-gray-600">مورّد مسجّل مسبقاً في «الموردون» (اختياري)</label>
          <Select value={form.supplier_id} onChange={(v) => {
            const sup = suppliers.find((x) => String(x.id) === String(v));
            // the consignment supplier takes the linked supplier's name unless one was typed
            setForm({ ...form, supplier_id: v, name: sup && (!form.name.trim() || form.name === form._autoName) ? sup.name : form.name, _autoName: sup ? sup.name : '' });
          }}>
            <option value="">— لا، أنشئ ملف مورّد جديد بنفس الاسم —</option>
            {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}{s.vat_registered ? ' — مسجل ضريبياً' : ''}</option>)}
          </Select>
        </div>
      )}
      {!linked && (
        <div className="mt-3 rounded-xl border p-3 bg-gray-50/60">
          <p className="text-sm font-medium text-gray-700">الحالة الضريبية للمورّد</p>
          <div className="grid grid-cols-2 gap-3">
            <div className="mt-2">
              <Select value={form.vat_registered} onChange={set('vat_registered')}>
                <option value="no">غير مسجل في الضريبة</option>
                <option value="yes">مسجل في الضريبة</option>
              </Select>
            </div>
            <div className="mt-2">
              <Select value={form.registration_type} onChange={set('registration_type')}>
                <option value="cr">سجل تجاري</option>
                <option value="freelance">وثيقة عمل حر</option>
                <option value="individual">فرد / أسرة منتجة</option>
              </Select>
            </div>
          </div>
          {form.vat_registered === 'yes' && <Field label="الرقم الضريبي للمورّد" value={form.vat_number} onChange={set('vat_number')} ltr />}
          <p className="text-xs text-gray-500 mt-2">المسجل في الضريبة يُضاف إلى مستحقه 15% ويُطلب منه فاتورة ضريبية عند السداد. المستندات (السجل، الشهادة، العنوان) تُرفع من شاشة «الموردون».</p>
        </div>
      )}
      <div className="mt-3 rounded-xl border p-3">
        <p className="text-sm font-medium text-gray-700">طريقة التسعير الافتراضية (يمكن تغييرها لكل صنف عند الاستلام)</p>
        <div className="grid grid-cols-2 gap-2 mt-2">
          {['percent', 'fixed'].map((m) => (
            <button key={m} type="button" onClick={() => set('default_pricing_model')(m)}
              className={`text-sm rounded-lg border px-3 py-2 ${form.default_pricing_model === m ? 'border-bayan-green bg-bayan-light/40 text-bayan-green font-medium' : 'border-gray-200 text-gray-600'}`}>
              {MODEL_LABEL[m]}
            </button>
          ))}
        </div>
        {form.default_pricing_model === 'percent'
          ? <Field label="نسبة المتجر % (للمورّد الباقي من السعر قبل الضريبة)" value={form.default_commission_percent} onChange={set('default_commission_percent')} ltr />
          : <p className="text-xs text-gray-500 mt-2">يُدخل سعر المورّد لكل صنف عند الاستلام (قبل ضريبة المورّد).</p>}
      </div>
      <Field label="اسم المورّد في أودو (للاستيراد — إن اختلف عن الاسم هنا)" value={form.odoo_name} onChange={set('odoo_name')} />
      <div className="grid grid-cols-2 gap-3">
        <Field label="مدة الإرجاع (أيام)" value={form.return_period_days} onChange={set('return_period_days')} ltr />
        <Field label="شروط السداد" value={form.payout_terms} onChange={set('payout_terms')} />
      </div>
      <SaveRow onClose={onClose} onSave={save} label={saving ? 'جارٍ الحفظ…' : undefined} />
    </Modal>
  );
}

const emptyIntakeLine = (model) => ({ item_text: '', qty: '', unit_price: '', pricing_model: model || '', commission_percent: '', supplier_price: '', barcode: '' });

function IntakeModal({ consignors, products, onClose, onSaved, onPrint }) {
  const [consignorId, setConsignorId] = useState('');
  const consignor = consignors.find((c) => c.id === parseInt(consignorId));
  const [lines, setLines] = useState([emptyIntakeLine()]);
  const [result, setResult] = useState(null);
  const setLine = (i, f, v) => setLines(lines.map((l, idx) => idx === i ? { ...l, [f]: v } : l));
  const addLine = () => setLines([...lines, emptyIntakeLine()]);
  const rmLine = (i) => setLines(lines.filter((_, idx) => idx !== i));
  const modelOf = (l) => l.pricing_model || consignor?.default_pricing_model || 'percent';

  const preview = (l) => {
    const price = parseFloat(l.unit_price);
    if (!price) return null;
    const net = price / 1.15;
    let sup;
    if (modelOf(l) === 'fixed') {
      sup = parseFloat(l.supplier_price);
      if (isNaN(sup)) return null;
    } else {
      const pct = l.commission_percent !== '' ? parseFloat(l.commission_percent) : (consignor?.default_commission_percent || 0);
      sup = net * (100 - pct) / 100;
    }
    const vat = consignor?.vat_registered ? sup * 0.15 : 0;
    return { net, sup, vat, margin: net - sup };
  };

  const save = async () => {
    if (!consignorId) { toast.error('اختر المورّد'); return; }
    const byName = {};
    products.forEach((pp) => { byName[(pp.name || '').trim()] = pp.id; });
    const chosen = lines.filter((l) => (l.item_text || '').trim() && l.qty);
    const meta = [];
    const payloadLines = chosen.map((l) => {
      const text = l.item_text.trim();
      const pid = byName[text];
      const model = modelOf(l);
      meta.push({ name: text, price: parseFloat(l.unit_price || 0) });
      return {
        ...(pid ? { product_id: pid } : { item_name: text }),
        qty: parseFloat(l.qty),
        unit_price: parseFloat(l.unit_price || 0),
        pricing_model: model,
        commission_percent: model === 'percent' && l.commission_percent !== '' ? parseFloat(l.commission_percent) : null,
        supplier_price: model === 'fixed' && l.supplier_price !== '' ? parseFloat(l.supplier_price) : null,
        barcode: l.barcode ? l.barcode.trim() : null,
      };
    });
    if (payloadLines.length === 0) { toast.error('أضف صنفاً واحداً على الأقل'); return; }
    try {
      const { data } = await consignmentAPI.createIntake({ consignor_id: parseInt(consignorId), lines: payloadLines });
      const rows = (data.items || []).map((it, idx) => ({
        name: meta[idx]?.name || '—', price: meta[idx]?.price, barcode: it.barcode,
      }));
      (data.warnings || []).forEach((w) => toast(w, { icon: '⚠️', duration: 8000 }));
      toast.success('تم استلام الأمانة');
      setResult(rows);
    } catch (e) { toast.error(apiError(e, 'تعذر الحفظ')); }
  };

  if (result) {
    return (
      <Modal title="تم الاستلام — الباركودات" wide onClose={() => { onSaved(); }}>
        <p className="text-sm text-gray-500 mb-3">اطبع هذه الباركودات وألصقها على الأصناف. يُمسح الباركود عند البيع في نقطة البيع.</p>
        <div className="divide-y border rounded-lg">
          {result.map((r, i) => (
            <div key={i} className="flex items-center justify-between p-3">
              <span className="font-medium text-gray-800 text-sm">{r.name}</span>
              <span className="font-mono text-sm bg-gray-100 px-3 py-1 rounded" dir="ltr">{r.barcode}</span>
            </div>
          ))}
        </div>
        <div className="flex gap-2 mt-4">
          <button onClick={() => onPrint(result.map((r) => ({ ...r, qty: 1 })))} className="flex-1 bg-gray-100 hover:bg-gray-200 text-gray-700 py-2 rounded-lg text-sm flex items-center justify-center gap-1"><HiOutlinePrinter /> طباعة الملصقات</button>
          <button onClick={() => { onSaved(); }} className="flex-1 bg-bayan-green hover:bg-bayan-dark text-white py-2 rounded-lg text-sm">تم</button>
        </div>
      </Modal>
    );
  }

  return (
    <Modal title="استلام أمانة" xwide onClose={onClose}>
      <div>
        <label className="text-sm text-gray-600">المورّد</label>
        <Select value={consignorId} onChange={setConsignorId}>
          <option value="">— اختر —</option>
          {consignors.filter((c) => c.is_active !== false).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </Select>
        {consignor && (
          <p className="text-xs text-gray-500 mt-1">
            {consignor.vat_registered ? 'مسجل في الضريبة — يُضاف 15% إلى مستحقه' : 'غير مسجل في الضريبة — لا ضريبة على مستحقه'}
            {' · '}الافتراضي: {MODEL_LABEL[consignor.default_pricing_model || 'percent']}
            {consignor.default_pricing_model !== 'fixed' && ` (نسبة المتجر ${consignor.default_commission_percent || 0}%)`}
          </p>
        )}
      </div>
      <datalist id="consign-products">
        {products.map((p) => <option key={p.id} value={p.name} />)}
      </datalist>
      <p className="mt-3 text-xs text-gray-400">اختر منتجاً موجوداً لإعادة البيع، أو اكتب اسم صنف جديد. سعر البيع شامل الضريبة. سعر المورّد (للسعر الثابت) قبل ضريبة المورّد.</p>
      <div className="mt-4 space-y-3">
        {lines.map((l, i) => {
          const model = modelOf(l);
          const pv = preview(l);
          return (
            <div key={i} className="rounded-xl border p-3 space-y-2">
              <div className="grid grid-cols-12 gap-2 items-end">
                <label className="col-span-12 sm:col-span-5 text-xs text-gray-500">الصنف
                  <input list="consign-products" value={l.item_text} onChange={(e) => setLine(i, 'item_text', e.target.value)}
                    placeholder="اختر منتجاً أو اكتب اسم صنف" className="mt-1 w-full px-2 py-2 rounded-lg border border-gray-300 outline-none bg-white text-sm text-gray-800" />
                </label>
                <label className="col-span-3 sm:col-span-2 text-xs text-gray-500">الكمية
                  <input type="number" step="any" value={l.qty} onChange={(e) => setLine(i, 'qty', e.target.value)}
                    className="mt-1 w-full px-1 py-2 rounded-lg border border-gray-300 text-center text-sm text-gray-800" />
                </label>
                <label className="col-span-5 sm:col-span-2 text-xs text-gray-500">سعر البيع (شامل)
                  <input type="number" step="any" value={l.unit_price} onChange={(e) => setLine(i, 'unit_price', e.target.value)}
                    className="mt-1 w-full px-2 py-2 rounded-lg border border-gray-300 text-center text-sm text-gray-800" />
                </label>
                <label className="col-span-4 sm:col-span-3 text-xs text-gray-500">باركود
                  <input type="text" dir="ltr" value={l.barcode} onChange={(e) => setLine(i, 'barcode', e.target.value)}
                    placeholder="تلقائي" className="mt-1 w-full px-2 py-2 rounded-lg border border-gray-300 text-center text-sm text-gray-800" />
                </label>
              </div>
              <div className="grid grid-cols-12 gap-2 items-end">
                <label className="col-span-12 sm:col-span-5 text-xs text-gray-500">طريقة التسعير
                  <select value={model} onChange={(e) => setLine(i, 'pricing_model', e.target.value)}
                    className="mt-1 w-full px-2 py-2 rounded-lg border border-gray-300 bg-white text-sm text-gray-800">
                    <option value="percent">{MODEL_LABEL.percent}</option>
                    <option value="fixed">{MODEL_LABEL.fixed}</option>
                  </select>
                </label>
                {model === 'percent' ? (
                  <label className="col-span-6 sm:col-span-3 text-xs text-gray-500">نسبة المتجر %
                    <input type="number" step="any" value={l.commission_percent} onChange={(e) => setLine(i, 'commission_percent', e.target.value)}
                      placeholder={`افتراضي ${consignor?.default_commission_percent ?? 0}`} className="mt-1 w-full px-2 py-2 rounded-lg border border-gray-300 text-center text-sm text-gray-800" />
                  </label>
                ) : (
                  <label className="col-span-6 sm:col-span-3 text-xs text-gray-500">سعر المورّد للوحدة
                    <input type="number" step="any" value={l.supplier_price} onChange={(e) => setLine(i, 'supplier_price', e.target.value)}
                      className="mt-1 w-full px-2 py-2 rounded-lg border border-gray-300 text-center text-sm text-gray-800" />
                  </label>
                )}
                <div className="col-span-5 sm:col-span-3 text-xs text-gray-500 leading-5">
                  {pv ? (<>
                    <div>للمورّد/وحدة: <b className="text-gray-800">{n2(pv.sup)}</b>{pv.vat ? <> + ض {n2(pv.vat)}</> : null}</div>
                    <div className={pv.margin <= 0 ? 'text-red-600' : ''}>هامش المتجر: <b>{n2(pv.margin)}</b> من {n2(pv.net)}</div>
                  </>) : '—'}
                </div>
                <button onClick={() => rmLine(i)} className="col-span-1 text-red-400 hover:text-red-600 flex justify-center pb-2" title="حذف السطر"><HiOutlineTrash /></button>
              </div>
            </div>
          );
        })}
        <button onClick={addLine} className="text-sm text-bayan-green hover:text-bayan-dark flex items-center gap-1"><HiOutlinePlus /> إضافة صنف</button>
      </div>
      <SaveRow onClose={onClose} onSave={save} label="استلام" />
    </Modal>
  );
}

const today = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Riyadh' });
const monthStart = () => today().slice(0, 8) + '01';
const ENTRY_TONE = { accrual: 'text-gray-800', reversal: 'text-red-600', payout: 'text-emerald-700', return: 'text-gray-500' };

function StatementModal({ consignorId, onClose, onPaid }) {
  const [st, setSt] = useState(null);
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(today());
  const [pay, setPay] = useState({ amount: '', doc_type: '', doc_number: '', doc_date: '', note: '' });
  const [busy, setBusy] = useState(false);
  const load = () => consignmentAPI.getStatement(consignorId, { date_from: from || undefined, date_to: to || undefined })
    .then(({ data }) => setSt(data)).catch((e) => toast.error(apiError(e, 'تعذر تحميل الكشف')));
  useEffect(() => { load(); }, [consignorId, from, to]);

  const payout = async () => {
    const a = parseFloat(pay.amount);
    if (isNaN(a) || a <= 0) { toast.error('أدخل مبلغاً صحيحاً'); return; }
    try {
      const { data } = await consignmentAPI.createPayout({
        consignor_id: consignorId, amount: a, note: pay.note || null,
        doc_type: pay.doc_type || null, doc_number: pay.doc_number || null, doc_date: pay.doc_date || null,
      });
      if (data.warning) toast(data.warning, { icon: '⚠️', duration: 9000 });
      toast.success('تم تسجيل الدفعة');
      setPay({ amount: '', doc_type: '', doc_number: '', doc_date: '', note: '' });
      load(); onPaid && onPaid();
    } catch (e) { toast.error(apiError(e, 'تعذر تسجيل الدفعة')); }
  };

  const exportPDF = async () => {
    if (!st) return;
    setBusy(true);
    try {
      const c = st.consignor, t = st.totals;
      await downloadReportPDF({
        title: 'كشف حساب مورّد أمانات',
        subtitle: `${c.name} — ${st.date_from ? `من ${st.date_from} إلى ${st.date_to || today()}` : 'كل الفترات'}`,
        meta: [['الحالة الضريبية', c.vat_registered ? `مسجل — ${c.vat_number || ''}` : 'غير مسجل'],
               ['طريقة التسعير الافتراضية', MODEL_LABEL[c.default_pricing_model] || '']],
        summary: [
          { label: 'الرصيد الافتتاحي', value: money(st.opening_balance) },
          { label: 'المبيعات قبل الضريبة', value: money(t.retail_net) },
          { label: 'مستحق المورّد (صافي)', value: money(t.supplier_net) },
          { label: 'ضريبة المورّد', value: money(t.supplier_vat) },
          { label: 'المستحق للفترة', value: money(t.due) },
          { label: 'المدفوع', value: money(t.paid) },
          { label: 'الرصيد الختامي', value: money(st.closing_balance) },
          { label: 'هامش المتجر', value: money(t.shop_margin) },
        ],
        sections: [
          { title: 'الحركات', columns: [
              { label: 'التاريخ', key: 'date', align: 'left' }, { label: 'النوع', key: 'type_label' },
              { label: 'المستند', value: (r) => ltr(r.document || '—'), align: 'left' },
              { label: 'الصنف', value: (r) => r.product_name || r.doc_type_label || r.note || '' },
              { label: 'الكمية', value: (r) => (r.qty == null ? '' : ltr(r.qty)) },
              { label: 'البيع قبل الضريبة', value: (r) => (r.retail_net == null ? '' : money(r.retail_net)) },
              { label: 'للمورّد', value: (r) => (r.supplier_net == null ? '' : money(r.supplier_net)) },
              { label: 'ضريبة', value: (r) => (r.supplier_vat == null ? '' : money(r.supplier_vat)) },
              { label: 'المبلغ', value: (r) => (r.amount < 0 ? neg(-r.amount) : money(r.amount)) }],
            rows: st.entries,
            footer: ['', '', '', 'الإجمالي', ltr(t.qty_sold - t.qty_returned_by_customers), money(t.retail_net),
                     money(t.supplier_net), money(t.supplier_vat), money(t.due - t.paid)] },
          { title: 'حركة المخزون', columns: [
              { label: 'الصنف', key: 'product_name' }, { label: 'الباركود', value: (r) => ltr(r.barcode), align: 'left' },
              { label: 'التسعير', value: (r) => (r.pricing_model === 'fixed' ? `ثابت ${money(r.supplier_price)}` : `نسبة المتجر ${r.commission_percent}%`) },
              { label: 'سعر البيع', value: (r) => money(r.unit_price) },
              { label: 'مستلم', value: (r) => ltr(r.received_in_period) }, { label: 'مباع', value: (r) => ltr(r.sold_in_period) },
              { label: 'مرتجع عملاء', value: (r) => ltr(r.customer_returns_in_period) },
              { label: 'أُعيد للمورّد', value: (r) => ltr(r.returned_to_supplier_in_period) },
              { label: 'المتبقي الآن', value: (r) => ltr(r.qty_remaining) }],
            rows: st.stock },
        ],
        filename: `كشف_${c.name}_${st.date_to || today()}`,
      });
    } catch (e) { toast.error('تعذر إنشاء ملف PDF'); }
    finally { setBusy(false); }
  };

  const t = st?.totals;
  return (
    <Modal title={st ? `كشف حساب — ${st.consignor.name}` : 'كشف حساب المورّد'} xwide onClose={onClose}>
      <div className="flex flex-wrap items-end gap-2 mb-4">
        <label className="text-xs text-gray-500">من
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="block mt-1 px-2 py-1.5 rounded-lg border border-gray-300 text-sm" />
        </label>
        <label className="text-xs text-gray-500">إلى
          <input type="date" value={to} onChange={(e) => setTo(e.target.value)} className="block mt-1 px-2 py-1.5 rounded-lg border border-gray-300 text-sm" />
        </label>
        <button onClick={() => { setFrom(''); setTo(''); }} className="text-xs text-bayan-green hover:underline pb-2">كل الفترات</button>
        <div className="flex-1" />
        <Button variant="secondary" size="sm" icon={<HiOutlineDocumentDownload />} loading={busy} onClick={exportPDF} disabled={!st}>تصدير PDF</Button>
      </div>
      {!st ? <p className="text-gray-400 text-sm">جارٍ التحميل…</p> : (
        <>
          <p className="text-xs text-gray-500 mb-2">
            {st.consignor.vat_registered ? `مسجل في الضريبة (${st.consignor.vat_number || '—'}) — مستحقه يشمل 15%` : 'غير مسجل في الضريبة — مستحقه بلا ضريبة'}
            {!st.consignor.documents_complete && st.consignor.missing_documents.length > 0 && (
              <span className="text-amber-700"> · مستندات ناقصة: {st.consignor.missing_documents.join('، ')}</span>
            )}
          </p>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center mb-4">
            <Stat label="الرصيد الافتتاحي" value={st.opening_balance} />
            <Stat label="المستحق للفترة" value={t.due} />
            <Stat label="المدفوع" value={t.paid} />
            <Stat label="الرصيد الختامي" value={st.closing_balance} highlight />
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs text-gray-600 mb-3">
            <span>مباع: <b>{t.qty_sold}</b> · مرتجع: <b>{t.qty_returned_by_customers}</b></span>
            <span>المبيعات قبل الضريبة: <b>{n2(t.retail_net)}</b></span>
            <span>للمورّد: <b>{n2(t.supplier_net)}</b> + ضريبة <b>{n2(t.supplier_vat)}</b></span>
            <span>هامش المتجر: <b>{n2(t.shop_margin)}</b></span>
          </div>
          <div className="max-h-64 overflow-auto border rounded-lg">
            <table className="w-full text-sm">
              <thead><tr className="text-gray-500 border-b sticky top-0 bg-white text-xs">
                <th className="py-2 text-right px-2">التاريخ</th><th className="text-right">النوع</th><th className="text-right">المستند</th>
                <th className="text-right">الصنف</th><th className="text-right">الكمية</th><th className="text-right">للمورّد</th>
                <th className="text-right">ضريبة</th><th className="text-right px-2">المبلغ</th>
              </tr></thead>
              <tbody>
                {st.entries.map((e) => (
                  <tr key={e.id} className={`border-b last:border-0 ${ENTRY_TONE[e.type] || ''}`}>
                    <td className="py-2 px-2 whitespace-nowrap">{e.date || '—'}</td>
                    <td className="whitespace-nowrap">{e.type_label}</td>
                    <td className="font-mono text-xs" dir="ltr">{e.document || '—'}</td>
                    <td className="text-xs">{e.product_name || e.doc_type_label || e.note || ''}</td>
                    <td dir="ltr" className="text-right">{e.qty ?? ''}</td>
                    <td>{e.supplier_net == null ? '' : n2(e.supplier_net)}</td>
                    <td>{e.supplier_vat == null ? '' : n2(e.supplier_vat)}</td>
                    <td className="px-2 font-medium" dir="ltr">{n2(e.amount)}</td>
                  </tr>
                ))}
                {st.entries.length === 0 && <tr><td colSpan="8" className="text-center text-gray-400 py-4">لا حركات في هذه الفترة.</td></tr>}
              </tbody>
            </table>
          </div>
          {st.stock.length > 0 && (
            <details className="mt-3">
              <summary className="text-sm text-gray-700 cursor-pointer">حركة المخزون للأصناف ({st.stock.length})</summary>
              <div className="overflow-auto border rounded-lg mt-2 max-h-48">
                <table className="w-full text-xs">
                  <thead><tr className="text-gray-500 border-b bg-white">
                    <th className="py-1.5 text-right px-2">الصنف</th><th className="text-right">التسعير</th><th>مستلم</th><th>مباع</th>
                    <th>مرتجع عملاء</th><th>أُعيد للمورّد</th><th>المتبقي</th>
                  </tr></thead>
                  <tbody>
                    {st.stock.map((r) => (
                      <tr key={r.id} className="border-b last:border-0 text-center">
                        <td className="py-1.5 px-2 text-right">{r.product_name}</td>
                        <td className="text-right">{r.pricing_model === 'fixed' ? `ثابت ${n2(r.supplier_price)}` : `نسبة ${r.commission_percent}%`}</td>
                        <td>{r.received_in_period}</td><td>{r.sold_in_period}</td><td>{r.customer_returns_in_period}</td>
                        <td>{r.returned_to_supplier_in_period}</td><td className="font-bold">{r.qty_remaining}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
          <div className="mt-4 pt-3 border-t space-y-2">
            <p className="text-sm font-medium text-gray-700 flex items-center gap-1"><HiOutlineCash /> تسجيل دفعة للمورّد</p>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              <input type="number" step="any" value={pay.amount} onChange={(e) => setPay({ ...pay, amount: e.target.value })}
                placeholder="المبلغ" dir="ltr" className="px-3 py-2 rounded-lg border border-gray-300 text-right text-sm" />
              <select value={pay.doc_type} onChange={(e) => setPay({ ...pay, doc_type: e.target.value })}
                className="px-3 py-2 rounded-lg border border-gray-300 bg-white text-sm">
                <option value="">مستند المورّد…</option>
                {(st.payout_doc_types || []).map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
              </select>
              <input value={pay.doc_number} onChange={(e) => setPay({ ...pay, doc_number: e.target.value })}
                placeholder="رقم المستند" dir="ltr" className="px-3 py-2 rounded-lg border border-gray-300 text-sm" />
              <input type="date" value={pay.doc_date} onChange={(e) => setPay({ ...pay, doc_date: e.target.value })}
                className="px-3 py-2 rounded-lg border border-gray-300 text-sm" />
            </div>
            <div className="flex gap-2">
              <input value={pay.note} onChange={(e) => setPay({ ...pay, note: e.target.value })}
                placeholder="ملاحظة (اختياري)" className="flex-1 px-3 py-2 rounded-lg border border-gray-300 text-sm" />
              <button onClick={payout} className="bg-bayan-green hover:bg-bayan-dark text-white px-5 py-2 rounded-lg flex items-center gap-1 text-sm">
                <HiOutlineCash /> تسجيل
              </button>
            </div>
          </div>
        </>
      )}
      <button onClick={onClose} className="mt-4 w-full bg-gray-100 hover:bg-gray-200 py-2 rounded-lg text-sm">إغلاق</button>
    </Modal>
  );
}



function ImportModal({ consignors, onClose, onPrint }) {
  const [file, setFile] = useState(null);
  const [pv, setPv] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [opt, setOpt] = useState({
    price_includes_vat: false, qty_source: 'file', fixed_qty: 1, supplier_price_source: 'cost',
    default_consignor_id: '', create_missing_vendors: true, new_vendor_model: 'percent', new_vendor_commission: '',
  });
  const [vmap, setVmap] = useState({});           // file vendor name -> existing consignor id
  const set = (k) => (v) => setOpt({ ...opt, [k]: v });

  const load = async (f, mapping) => {
    setBusy(true);
    try { const { data } = await consignmentAPI.importPreview(f, mapping); setPv(data); }
    catch (e) { toast.error(apiError(e, 'تعذر قراءة الملف')); }
    finally { setBusy(false); }
  };
  const pick = (f) => { if (!f) return; setFile(f); setPv(null); setResult(null); load(f); };
  const remap = (field, col) => load(file, { ...pv.mapping, [field]: col === '' ? null : parseInt(col) });

  // the server matched each file vendor (same name or remembered Odoo name, spacing/hamza-insensitive)
  const byName = {};
  (pv?.vendors || []).forEach((v) => {
    const c = v.consignor_id && consignors.find((x) => x.id === v.consignor_id);
    if (c) byName[v.name.trim()] = c;
  });
  const consignorOf = (r) => (vmap[r.vendor] ? consignors.find((c) => c.id === parseInt(vmap[r.vendor])) : null)
    || byName[(r.vendor || '').trim()]
    || (r.vendor && opt.create_missing_vendors ? { name: r.vendor, default_pricing_model: opt.new_vendor_model, _new: true } : null)
    || (opt.default_consignor_id ? consignors.find((c) => c.id === parseInt(opt.default_consignor_id)) : null);
  const problems = (r) => {
    const p = [];
    const c = consignorOf(r);
    if (!c) p.push('بلا مورّد');
    if (!(r.price > 0)) p.push('لا سعر');
    const q = opt.qty_source === 'file' ? r.qty : parseFloat(opt.fixed_qty);
    if (!(q > 0)) p.push('الكمية صفر');
    if (c && c.default_pricing_model === 'fixed') {
      const sp = opt.supplier_price_source === 'vendor_price' ? r.vendor_price : r.cost;
      if (sp == null || sp < 0) p.push('لا سعر للمورّد');
    }
    return p;
  };
  const retail = (r) => (r.price || 0) * (opt.price_includes_vat ? 1 : 1.15);
  const rows = pv?.rows || [];
  const ok = rows.filter((r) => problems(r).length === 0);

  const doImport = async () => {
    if (opt.create_missing_vendors && opt.new_vendor_model === 'percent' && opt.new_vendor_commission === '') {
      toast.error('أدخل نسبة المتجر للموردين الجدد'); return;
    }
    setBusy(true);
    try {
      const { data } = await consignmentAPI.importCommit({
        rows, ...opt, fixed_qty: parseFloat(opt.fixed_qty) || 1,
        vendor_map: Object.fromEntries(Object.entries(vmap).filter(([, v]) => v).map(([k, v]) => [k, parseInt(v)])),
        default_consignor_id: opt.default_consignor_id ? parseInt(opt.default_consignor_id) : null,
        new_vendor_commission: parseFloat(opt.new_vendor_commission || 0), skip_invalid: true,
      });
      setResult(data);
      toast.success(`تم استيراد ${data.imported} صنف`);
    } catch (e) { toast.error(apiError(e, 'تعذر الاستيراد')); }
    finally { setBusy(false); }
  };

  if (result) {
    return (
      <Modal title="نتيجة الاستيراد" xwide onClose={onClose}>
        <div className="grid grid-cols-3 gap-2 text-center mb-4">
          <div className="rounded-lg bg-emerald-50 p-3"><p className="text-xs text-gray-500">مستورد</p><p className="font-bold text-emerald-700 text-xl">{result.imported}</p></div>
          <div className="rounded-lg bg-amber-50 p-3"><p className="text-xs text-gray-500">متجاوز</p><p className="font-bold text-amber-700 text-xl">{result.skipped.length}</p></div>
          <div className="rounded-lg bg-gray-50 p-3"><p className="text-xs text-gray-500">موردون جدد</p><p className="font-bold text-gray-700 text-xl">{result.created_vendors.length}</p></div>
        </div>
        {result.created_vendors.length > 0 && (
          <p className="text-sm text-gray-600 mb-2">أُنشئ: {result.created_vendors.join('، ')} — أكمل حالتهم الضريبية ومستنداتهم من «تعديل» وشاشة «الموردون».</p>
        )}
        {result.skipped.length > 0 && (
          <div className="max-h-40 overflow-auto border rounded-lg text-xs mb-3">
            {result.skipped.map((s) => (
              <div key={s.line} className="flex justify-between px-3 py-1.5 border-b last:border-0">
                <span>السطر {s.line}: {s.name}</span><span className="text-amber-700">{s.problems.join('، ')}</span>
              </div>
            ))}
          </div>
        )}
        <div className="flex gap-2">
          <button onClick={() => onPrint(result.items.map((i) => ({ name: i.name, barcode: i.barcode, price: i.price, qty: Math.max(1, Math.round(i.qty)) })))}
            className="flex-1 bg-gray-100 hover:bg-gray-200 text-gray-700 py-2 rounded-lg text-sm flex items-center justify-center gap-1"><HiOutlinePrinter /> طباعة ملصقات المستورد</button>
          <button onClick={onClose} className="flex-1 bg-bayan-green hover:bg-bayan-dark text-white py-2 rounded-lg text-sm">تم</button>
        </div>
      </Modal>
    );
  }

  return (
    <Modal title="استيراد أصناف الأمانات من أودو" xwide onClose={onClose}>
      <div className="rounded-xl bg-blue-50 border border-blue-100 p-3 text-sm text-blue-900 space-y-1 mb-3">
        <p className="font-medium">التصدير من أودو 17</p>
        <p>المخزون ← المنتجات ← عرض القائمة ← حدد المنتجات ← إجراء ← تصدير، واختر الحقول: الاسم، المرجع الداخلي، الباركود، سعر البيع، التكلفة، الكمية في اليد، البائعون/البائع، البائعون/السعر — ثم صدّر بصيغة XLSX.</p>
      </div>
      <input type="file" accept=".xlsx,.csv" onChange={(e) => pick(e.target.files[0])} className="text-sm" />
      {busy && <p className="text-sm text-gray-500 mt-2">جارٍ القراءة…</p>}
      {pv && (
        <div className="space-y-4 mt-4">
          <div>
            <p className="text-sm font-medium text-gray-700 mb-1">الأعمدة (اكتُشفت تلقائياً — صحّح عند الحاجة)</p>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
              {pv.fields.map((f) => (
                <label key={f.key} className="text-xs text-gray-500">{f.label}
                  <select value={pv.mapping[f.key] ?? ''} onChange={(e) => remap(f.key, e.target.value)}
                    className="mt-1 w-full px-2 py-1.5 rounded-lg border border-gray-300 bg-white text-sm text-gray-800">
                    <option value="">— لا يوجد —</option>
                    {pv.headers.map((h, i) => <option key={i} value={i}>{h || `عمود ${i + 1}`}</option>)}
                  </select>
                </label>
              ))}
            </div>
          </div>

          {(pv.vendor_from_category || pv.skipped_group_rows > 0) && (
            <p className="text-xs text-gray-600 bg-gray-50 border rounded-lg p-2">
              {pv.vendor_from_category && 'لا يوجد عمود للمورّد: أُخذ اسم المورّد من «فئة المنتج» (الجزء بعد «-»). '}
              {pv.skipped_group_rows > 0 && `تم تجاهل ${pv.skipped_group_rows} صف مجاميع (تصدير مجمّع حسب الفئة).`}
            </p>
          )}
          <div className="grid sm:grid-cols-2 gap-3">
            <div className="rounded-xl border p-3 space-y-2 text-sm">
              <p className="font-medium text-gray-700">الأسعار والكميات</p>
              <label className="flex items-center gap-2"><input type="checkbox" checked={opt.price_includes_vat} onChange={(e) => set('price_includes_vat')(e.target.checked)} />
                سعر البيع في الملف شامل الضريبة <span className="text-xs text-gray-400">(في أودو عادة غير شامل — يُضاف 15%)</span></label>
              <label className="flex items-center gap-2">الكمية:
                <select value={opt.qty_source} onChange={(e) => set('qty_source')(e.target.value)} className="px-2 py-1 rounded border border-gray-300 bg-white">
                  <option value="file">من الملف (الكمية في اليد)</option><option value="fixed">كمية ثابتة لكل صنف</option>
                </select>
                {opt.qty_source === 'fixed' && <input type="number" value={opt.fixed_qty} onChange={(e) => set('fixed_qty')(e.target.value)} className="w-16 px-2 py-1 rounded border border-gray-300" />}
              </label>
              <label className="flex items-center gap-2">سعر المورّد (للسعر الثابت):
                <select value={opt.supplier_price_source} onChange={(e) => set('supplier_price_source')(e.target.value)} className="px-2 py-1 rounded border border-gray-300 bg-white">
                  <option value="cost">التكلفة</option><option value="vendor_price">البائعون/السعر</option>
                </select>
              </label>
            </div>
            <div className="rounded-xl border p-3 space-y-2 text-sm">
              <p className="font-medium text-gray-700">الموردون في الملف ({pv.vendors.length})</p>
              <div className="max-h-32 overflow-auto text-xs space-y-1">
                {pv.vendors.map((v) => (
                  <div key={v.name} className="flex items-center justify-between gap-2"><span>{v.name} ({v.rows})</span>
                    {byName[v.name.trim()] ? <span className="text-emerald-700">= {byName[v.name.trim()].name}</span> : (
                      <select value={vmap[v.name] || ''} onChange={(e) => setVmap({ ...vmap, [v.name]: e.target.value })}
                        className="px-1 py-0.5 rounded border border-gray-300 bg-white text-xs max-w-[55%]">
                        <option value="">{opt.create_missing_vendors ? 'جديد' : '— يُتجاوز —'}</option>
                        {consignors.map((c) => <option key={c.id} value={c.id}>= {c.name}</option>)}
                      </select>
                    )}</div>
                ))}
              </div>
              <label className="flex items-center gap-2"><input type="checkbox" checked={opt.create_missing_vendors} onChange={(e) => set('create_missing_vendors')(e.target.checked)} />أنشئ الموردين الجدد</label>
              {opt.create_missing_vendors && (
                <div className="flex items-center gap-2 text-xs">
                  <select value={opt.new_vendor_model} onChange={(e) => set('new_vendor_model')(e.target.value)} className="px-2 py-1 rounded border border-gray-300 bg-white">
                    <option value="percent">{MODEL_LABEL.percent}</option><option value="fixed">{MODEL_LABEL.fixed}</option>
                  </select>
                  {opt.new_vendor_model === 'percent' && <input type="number" placeholder="نسبة المتجر %" value={opt.new_vendor_commission} onChange={(e) => set('new_vendor_commission')(e.target.value)} className="w-28 px-2 py-1 rounded border border-gray-300" />}
                </div>
              )}
              {pv.rows_without_vendor > 0 && (
                <label className="block text-xs text-gray-500">أصناف بلا مورّد ({pv.rows_without_vendor}) تُسند إلى:
                  <select value={opt.default_consignor_id} onChange={(e) => set('default_consignor_id')(e.target.value)} className="mt-1 w-full px-2 py-1 rounded border border-gray-300 bg-white text-sm">
                    <option value="">— تُتجاوز —</option>
                    {consignors.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select>
                </label>
              )}
            </div>
          </div>

          <div className="max-h-64 overflow-auto border rounded-lg">
            <table className="w-full text-xs">
              <thead className="bg-gray-50 text-gray-500 sticky top-0"><tr>
                <th className="text-right px-2 py-1.5">السطر</th><th className="text-right">الصنف</th><th className="text-right">الباركود</th>
                <th>الكمية</th><th>سعر البيع (شامل)</th><th className="text-right">المورّد</th><th className="text-right px-2">الحالة</th>
              </tr></thead>
              <tbody>
                {rows.slice(0, 300).map((r) => {
                  const p = problems(r);
                  const c = consignorOf(r);
                  return (
                    <tr key={r.line} className={`border-t ${p.length ? 'bg-amber-50/60' : ''}`}>
                      <td className="px-2 py-1">{r.line}</td><td>{r.name}</td><td className="font-mono" dir="ltr">{r.barcode || 'تلقائي'}</td>
                      <td className="text-center">{opt.qty_source === 'file' ? r.qty : opt.fixed_qty}</td>
                      <td className="text-center">{r.price ? retail(r).toFixed(2) : '—'}</td>
                      <td>{c ? `${c.name}${c._new ? ' (جديد)' : ''}` : '—'}</td>
                      <td className={`px-2 ${p.length ? 'text-amber-700' : 'text-emerald-700'}`}>{p.length ? p.join('، ') : 'جاهز'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between gap-3">
            <p className="text-sm text-gray-600">جاهز: <b>{ok.length}</b> من {rows.length} — الباقي يُتجاوز.</p>
            <Button onClick={doImport} loading={busy} disabled={!ok.length}>استيراد {ok.length} صنف</Button>
          </div>
        </div>
      )}
    </Modal>
  );
}

// ---- 2o: selling-price changes ----
const SOURCE_LABEL = { manual: 'يدوي', odoo: 'من أودو' };
function PriceModal({ lot, onClose, onSaved, onPrint }) {
  const fixed = lot.pricing_model === 'fixed';
  const [price, setPrice] = useState(String(lot.unit_price));
  const [sp, setSp] = useState(fixed ? String(lot.supplier_price ?? '') : '');
  const [note, setNote] = useState('');
  const [hist, setHist] = useState([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => { consignmentAPI.priceHistory(lot.id).then(({ data }) => setHist(data)).catch(() => {}); }, [lot.id]);
  const p = parseFloat(price);
  const net = p > 0 ? p / 1.15 : 0;
  const supplierNet = fixed ? parseFloat(sp) : net * (1 - (lot.commission_percent || 0) / 100);
  const save = async () => {
    if (!(p > 0)) { toast.error('أدخل سعر بيع صحيحاً'); return; }
    setBusy(true);
    try {
      const { data } = await consignmentAPI.changePrice(lot.id, {
        unit_price: p, supplier_price: fixed && sp !== '' ? parseFloat(sp) : null, note: note || null });
      if (!data.changed) toast('لم يتغير شيء');
      else {
        toast.success('حُفظ السعر الجديد');
        if (data.warning) toast.error(data.warning, { duration: 6000 });
        if (window.confirm('طباعة ملصقات بالسعر الجديد؟')) {
          onPrint([{ name: lot.product_name, barcode: lot.barcode, price: p, qty: Math.max(1, Math.round(lot.qty_remaining || 1)) }]);
        }
      }
      onSaved();
    } catch (e) { toast.error(apiError(e, 'تعذر الحفظ')); } finally { setBusy(false); }
  };
  return (
    <Modal title={`تعديل سعر البيع — ${lot.product_name}`} onClose={onClose} wide>
      <p className="text-xs text-gray-500">
        يُطبَّق على الكمية المتبقية ({lot.qty_remaining}) فقط. الفواتير السابقة ومستحقات المورّد المسجلة لا تتغير.
      </p>
      <Field label="سعر البيع الجديد (شامل الضريبة)" value={price} onChange={setPrice} ltr />
      {fixed && <Field label="سعر المورّد للوحدة (قبل الضريبة)" value={sp} onChange={setSp} ltr />}
      <Field label="ملاحظة (اختياري)" value={note} onChange={setNote} />
      {p > 0 && (
        <div className="mt-3 text-sm bg-gray-50 rounded-lg p-3 space-y-1">
          <div>قبل الضريبة: <b>{n2(net)}</b></div>
          <div>للمورّد عن الوحدة: <b>{n2(supplierNet)}</b>
            {!fixed && <span className="text-xs text-gray-500"> (نسبة المتجر {lot.commission_percent}%، يتبع السعر الجديد)</span>}</div>
          <div className={net - supplierNet <= 0 ? 'text-red-600 font-bold' : ''}>هامش المتجر عن الوحدة: <b>{n2(net - supplierNet)}</b></div>
        </div>
      )}
      {hist.length > 0 && (
        <div className="mt-4">
          <p className="text-sm font-bold text-gray-700 mb-1">سجل التغييرات</p>
          <table className="w-full text-xs">
            <thead><tr className="text-gray-500 border-b"><th className="text-right py-1">التاريخ</th><th className="text-right">من</th>
              <th className="text-right">السعر</th><th className="text-right">المصدر</th><th className="text-right">بواسطة</th></tr></thead>
            <tbody>{hist.map((h, i) => (
              <tr key={i} className="border-b last:border-0">
                <td className="py-1" dir="ltr">{h.at ? new Date(h.at).toLocaleString('en-GB', { timeZone: 'Asia/Riyadh' }) : ''}</td>
                <td>{n2(h.old_price)}</td><td className="font-bold">{n2(h.new_price)}</td>
                <td>{SOURCE_LABEL[h.source] || h.source}</td><td>{h.by || '—'}</td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
      <div className="flex gap-2 mt-5">
        <button onClick={save} disabled={busy} className="flex-1 bg-bayan-green hover:bg-bayan-dark text-white py-2 rounded-lg text-sm disabled:opacity-60">حفظ السعر</button>
        <button onClick={onClose} className="px-5 py-2 bg-gray-100 hover:bg-gray-200 rounded-lg text-sm">إلغاء</button>
      </div>
    </Modal>
  );
}

function OdooPricesModal({ onClose, onPrint }) {
  const [file, setFile] = useState(null);
  const [opt, setOpt] = useState({ price_includes_vat: false, update_supplier_price: false, supplier_price_source: 'cost' });
  const [pv, setPv] = useState(null);
  const [sel, setSel] = useState({});
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  const load = async (f, o, mapping) => {
    setBusy(true);
    try {
      const { data } = await consignmentAPI.pricesPreview(f, o, mapping);
      setPv(data);
      setSel(Object.fromEntries(data.changes.map((c) => [c.lot_id, true])));
    } catch (e) { toast.error(apiError(e, 'تعذر قراءة الملف')); setPv(null); }
    finally { setBusy(false); }
  };
  const pick = (f) => { if (!f) return; setFile(f); setResult(null); load(f, opt); };
  const setO = (k, v) => { const o = { ...opt, [k]: v }; setOpt(o); if (file) load(file, o, pv?.mapping); };
  const remap = (field, col) => load(file, opt, { ...pv.mapping, [field]: col === '' ? null : parseInt(col) });
  const chosen = (pv?.changes || []).filter((c) => sel[c.lot_id]);

  const apply = async () => {
    if (!chosen.length) return;
    if (!window.confirm(`تطبيق الأسعار الجديدة على ${chosen.length} دفعة؟`)) return;
    setBusy(true);
    try {
      const { data } = await consignmentAPI.pricesCommit({ rows: pv.rows, ...opt, lot_ids: chosen.map((c) => c.lot_id) });
      setResult({ ...data, printed: chosen });
      toast.success(`تم تحديث ${data.applied} دفعة`);
    } catch (e) { toast.error(apiError(e, 'تعذر التطبيق')); } finally { setBusy(false); }
  };

  if (result) {
    return (
      <Modal title="تم تحديث الأسعار" onClose={onClose} wide>
        <p className="text-sm">حُدّث سعر <b>{result.applied}</b> دفعة. الأصناف غير الموجودة في الملف لم تتغير.</p>
        {result.warnings.length > 0 && (
          <div className="mt-3 bg-amber-50 border border-amber-200 rounded-lg p-3 text-xs text-amber-800 space-y-1">
            {result.warnings.map((w) => <div key={w}>{w}</div>)}
          </div>
        )}
        <p className="text-xs text-gray-500 mt-3">حدّث شاشة نقطة البيع على الأجهزة (أو أعد تحميلها) لتظهر الأسعار الجديدة، واطبع ملصقات جديدة للرفوف.</p>
        <div className="flex gap-2 mt-5">
          <button onClick={() => onPrint(result.printed.map((c) => ({ name: c.name, barcode: c.barcode, price: c.new_price, qty: Math.max(1, Math.round(c.qty_remaining || 1)) })))}
            className="flex-1 bg-bayan-green hover:bg-bayan-dark text-white py-2 rounded-lg text-sm">طباعة ملصقات بالأسعار الجديدة</button>
          <button onClick={onClose} className="px-5 py-2 bg-gray-100 hover:bg-gray-200 rounded-lg text-sm">إغلاق</button>
        </div>
      </Modal>
    );
  }

  return (
    <Modal title="تحديث أسعار الأمانات من أودو" onClose={onClose} xwide>
      <p className="text-xs text-gray-500">
        صدّر المنتجات من أودو (الاسم، الباركود، سعر البيع؛ واختيارياً التكلفة أو سعر المورّد) ثم ارفع الملف.
        تُطابَق الأصناف بالباركود ثم بالاسم، ويُطبَّق السعر على الكمية المتبقية فقط. لا يُحفظ شيء قبل «تطبيق».
      </p>
      <input type="file" accept=".xlsx,.csv" className="mt-3 text-sm" onChange={(e) => pick(e.target.files[0])} />
      <div className="flex flex-wrap gap-4 mt-3 text-sm">
        <label className="flex items-center gap-2"><input type="checkbox" checked={opt.price_includes_vat}
          onChange={(e) => setO('price_includes_vat', e.target.checked)} /> أسعار الملف شاملة الضريبة</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={opt.update_supplier_price}
          onChange={(e) => setO('update_supplier_price', e.target.checked)} /> تحديث سعر المورّد (للتسعير الثابت)</label>
        {opt.update_supplier_price && (
          <select value={opt.supplier_price_source} onChange={(e) => setO('supplier_price_source', e.target.value)}
            className="border rounded px-2 py-1 text-sm">
            <option value="cost">من عمود التكلفة</option>
            <option value="vendor_price">من عمود سعر المورّد</option>
          </select>
        )}
      </div>
      {busy && <p className="text-sm text-gray-500 mt-3">جارٍ القراءة…</p>}
      {pv && (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap gap-2 text-xs">
            {pv.fields.filter((f) => ['name', 'barcode', 'price', 'cost', 'vendor_price', 'vendor'].includes(f.key)).map((f) => (
              <label key={f.key} className="flex items-center gap-1 bg-gray-50 rounded px-2 py-1">{f.label}:
                <select value={pv.mapping[f.key] ?? ''} onChange={(e) => remap(f.key, e.target.value)} className="bg-transparent">
                  <option value="">—</option>
                  {pv.headers.map((h, i) => <option key={i} value={i}>{h}</option>)}
                </select>
              </label>
            ))}
          </div>
          {pv.vat_hint && <div className="bg-amber-50 border border-amber-200 text-amber-800 rounded-lg p-2 text-sm">{pv.vat_hint}</div>}
          <div className="flex flex-wrap gap-3 text-sm">
            <span className="bg-bayan-light/50 rounded px-2 py-1">سيتغير: <b>{pv.changes.length}</b></span>
            <span className="bg-gray-100 rounded px-2 py-1">بلا تغيير: <b>{pv.unchanged}</b></span>
            <span className="bg-gray-100 rounded px-2 py-1">غير موجود في نقطة البيع: <b>{pv.not_found.length}</b></span>
            <span className="bg-gray-100 rounded px-2 py-1">أمانات ليست في الملف: <b>{pv.lots_not_in_file}</b></span>
          </div>
          {pv.changes.length > 0 && (
            <div className="overflow-x-auto max-h-[45vh] border rounded-lg">
              <table className="w-full text-xs">
                <thead className="bg-gray-50 sticky top-0"><tr className="text-gray-600">
                  <th className="p-2"><input type="checkbox" checked={chosen.length === pv.changes.length}
                    onChange={(e) => setSel(Object.fromEntries(pv.changes.map((c) => [c.lot_id, e.target.checked])))} /></th>
                  <th className="text-right p-2">الصنف</th><th className="text-right">المورّد</th><th className="text-right">المتبقي</th>
                  <th className="text-right">السعر الحالي</th><th className="text-right">الجديد</th><th className="text-right">التغيّر</th>
                  <th className="text-right">سعر المورّد</th><th className="text-right"></th>
                </tr></thead>
                <tbody>{pv.changes.map((c) => (
                  <tr key={c.lot_id} className="border-t">
                    <td className="p-2"><input type="checkbox" checked={!!sel[c.lot_id]} onChange={(e) => setSel({ ...sel, [c.lot_id]: e.target.checked })} /></td>
                    <td className="p-2">{c.name}<div className="text-gray-400 font-mono" dir="ltr">{c.barcode}</div></td>
                    <td>{c.consignor}</td><td>{c.qty_remaining}</td>
                    <td>{n2(c.old_price)}</td><td className="font-bold">{n2(c.new_price)}</td>
                    <td className={c.change_pct < 0 ? 'text-red-600' : 'text-green-700'} dir="ltr">{c.change_pct == null ? '' : `${c.change_pct > 0 ? '+' : ''}${c.change_pct}%`}</td>
                    <td>{c.model === 'fixed'
                      ? (c.new_supplier_price !== c.old_supplier_price ? `${n2(c.old_supplier_price)} ← ${n2(c.new_supplier_price)}` : n2(c.old_supplier_price))
                      : <span className="text-gray-400">نسبة</span>}</td>
                    <td className="text-amber-600">{c.warning ? '⚠ بلا هامش' : ''}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          )}
          {pv.not_found.length > 0 && (
            <details className="text-xs text-gray-500"><summary>أصناف في الملف لا توجد كأمانة متاحة ({pv.not_found.length})</summary>
              <div className="mt-1">{pv.not_found.slice(0, 200).map((x) => `${x.name}${x.barcode ? ` (${x.barcode})` : ''}`).join('، ')}</div>
            </details>
          )}
          <div className="flex gap-2 pt-2">
            <button onClick={apply} disabled={busy || !chosen.length}
              className="flex-1 bg-bayan-green hover:bg-bayan-dark text-white py-2 rounded-lg text-sm disabled:opacity-50">تطبيق على {chosen.length} دفعة</button>
            <button onClick={onClose} className="px-5 py-2 bg-gray-100 hover:bg-gray-200 rounded-lg text-sm">إلغاء</button>
          </div>
        </div>
      )}
    </Modal>
  );
}

// ---- small shared UI ----
function Modal({ title, children, onClose, wide, xwide }) {
  return (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center p-4 z-40" onClick={onClose}>
      <div className={`bg-white rounded-2xl shadow-xl w-full ${xwide ? 'max-w-4xl' : wide ? 'max-w-xl' : 'max-w-md'} p-6 max-h-[88vh] overflow-auto`} onClick={(e) => e.stopPropagation()}>
        <h2 className="text-lg font-bold text-gray-800 mb-4">{title}</h2>
        {children}
      </div>
    </div>
  );
}
function Field({ label, value, onChange, ltr }) {
  return (
    <div className="mt-3">
      <label className="text-sm text-gray-600">{label}</label>
      <input value={value} onChange={(e) => onChange(e.target.value)} dir={ltr ? 'ltr' : undefined}
        className={`w-full mt-1 px-3 py-2 rounded-lg border border-gray-300 outline-none focus:ring-2 focus:ring-bayan-green ${ltr ? 'text-left' : ''}`} />
    </div>
  );
}
function Select({ value, onChange, children }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}
      className="w-full mt-1 px-3 py-2 rounded-lg border border-gray-300 outline-none focus:ring-2 focus:ring-bayan-green bg-white">
      {children}
    </select>
  );
}
function SaveRow({ onClose, onSave, label }) {
  return (
    <div className="flex gap-2 mt-5">
      <button onClick={onSave} className="flex-1 bg-bayan-green hover:bg-bayan-dark text-white py-2 rounded-lg text-sm">{label || 'حفظ'}</button>
      <button onClick={onClose} className="px-5 py-2 bg-gray-100 hover:bg-gray-200 rounded-lg text-sm">إلغاء</button>
    </div>
  );
}
function Stat({ label, value, highlight }) {
  return (
    <div className={`rounded-lg p-3 ${highlight ? 'bg-bayan-light/40' : 'bg-gray-50'}`}>
      <p className="text-xs text-gray-500">{label}</p>
      <p className="font-bold text-gray-800 flex items-center justify-center gap-1">{value.toFixed(2)} <SarIcon className="w-3.5 h-3.5" /></p>
    </div>
  );
}
