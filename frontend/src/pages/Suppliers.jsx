import { useState, useEffect, useRef } from 'react';
import { can } from '../utils/perms';
import { suppliersAPI, apiError } from '../services/api';
import ArchiveDialog from '../components/ArchiveDialog';
import toast from 'react-hot-toast';
import {
  HiOutlineTruck, HiOutlinePlus, HiOutlineTrash, HiOutlineCheckCircle,
  HiOutlineExclamationCircle, HiOutlineUpload, HiOutlineDocumentText,
} from 'react-icons/hi';

const DOC_HINT = {
  cr: { ph: '1010123456', rule: 'الرقم: 10 أرقام' },
  freelance: { ph: 'FL-123456789', rule: 'رقم وثيقة العمل الحر كما في الوثيقة' },
  vat: { ph: '300000000000003', rule: 'الرقم: 15 رقماً يبدأ وينتهي بـ 3' },
  national_address: { ph: 'RRRD2929', rule: 'العنوان المختصر: 4 حروف ثم 4 أرقام' },
};

const DOC_TYPES = [
  { key: 'cr', label: 'السجل التجاري' },
  { key: 'vat', label: 'الشهادة الضريبية' },
  { key: 'national_address', label: 'العنوان الوطني' },
];

export default function Suppliers() {
  const [suppliers, setSuppliers] = useState([]);
  const [newSupplier, setNewSupplier] = useState({ name: '', iban: '', payment_terms: '', vat_registered: 'no', registration_type: 'cr' });
  const [selected, setSelected] = useState(null); // detail w/ compliance
  const [docForms, setDocForms] = useState({});   // doc_type -> { number, expiry_date }
  const [savedAt, setSavedAt] = useState({});     // doc_type -> 'تم حفظ …' (clear confirmation)
  const editable = can('suppliers');
  const submittingRef = useRef(false);
  const [archiving, setArchiving] = useState(null);
  const [showArchived, setShowArchived] = useState(false);

  useEffect(() => { load(); }, [showArchived]); // eslint-disable-line react-hooks/exhaustive-deps

  const load = async () => {
    try {
      const res = await suppliersAPI.getAll(null, showArchived);
      setSuppliers(res.data);
    } catch (err) { toast.error(apiError(err, 'خطأ في التحميل')); }
  };

  const selectSupplier = async (id) => {
    try {
      const res = await suppliersAPI.get(id);
      setSelected(res.data);
      const forms = {};
      res.data.compliance.documents.forEach((d) => {
        forms[d.doc_type] = { number: d.number || '', expiry_date: d.expiry_date || '' };
      });
      setDocForms(forms);
    } catch (err) { toast.error(apiError(err, 'خطأ')); }
  };

  const refreshSelected = (detail) => {
    setSelected(detail);
    const forms = {};
    detail.compliance.documents.forEach((d) => {
      forms[d.doc_type] = { number: d.number || '', expiry_date: d.expiry_date || '' };
    });
    setDocForms(forms);
    load(); // update list badges
  };

  const createSupplier = async () => {
    if (!newSupplier.name.trim()) { toast.error('أدخل اسم المورّد'); return; }
    if (submittingRef.current) return;
    submittingRef.current = true;
    try {
      const res = await suppliersAPI.create({
        name: newSupplier.name.trim(),
        iban: newSupplier.iban.trim() || null,
        payment_terms: newSupplier.payment_terms.trim() || null,
        vat_registered: newSupplier.vat_registered === 'yes',
        registration_type: newSupplier.registration_type,
      });
      toast.success(`تمت إضافة المورّد «${newSupplier.name.trim()}» — أكمل مستنداته في اللوحة المجاورة`);
      setNewSupplier({ name: '', iban: '', payment_terms: '', vat_registered: 'no', registration_type: 'cr' });
      await load();
      refreshSelected(res.data);
    } catch (err) {
      toast.error(apiError(err, 'خطأ في الإضافة'));
    } finally { submittingRef.current = false; }
  };

  const updateStatus = async (patch) => {
    try {
      const { data } = await suppliersAPI.update(selected.id, patch);
      refreshSelected(data);
      await load();
      toast.success('تم تحديث بيانات المورّد');
    } catch (err) { toast.error(apiError(err, 'تعذر التحديث')); }
  };

  const deactivate = (id) => setArchiving(suppliers.find((x) => x.id === id) || null);
  const restore = async (sup) => {
    try { await suppliersAPI.restore(sup.id); toast.success(`تمت استعادة «${sup.name}»`); load(); }
    catch (e) { toast.error(apiError(e, 'تعذّرت الاستعادة')); }
  };

  const saveDoc = async (docType) => {
    const form = docForms[docType] || {};
    try {
      const res = await suppliersAPI.upsertDoc(selected.id, {
        doc_type: docType,
        number: form.number || null,
        expiry_date: form.expiry_date || null,
      });
      toast.success('تم حفظ بيانات المستند');
      setSavedAt({ ...savedAt, [docType]: '✓ تم حفظ الرقم والتاريخ' });
      refreshSelected(res.data);
    } catch (err) { toast.error(apiError(err, 'خطأ في الحفظ')); }
  };

  const uploadDoc = async (docType, file) => {
    if (!file) return;
    try {
      const res = await suppliersAPI.uploadDoc(selected.id, docType, file);
      toast.success('تم رفع صورة المستند');
      setSavedAt({ ...savedAt, [docType]: '✓ تم رفع صورة المستند' });
      refreshSelected(res.data);
    } catch (err) { toast.error(apiError(err, 'خطأ في الرفع')); }
  };

  const verifyDoc = async (docType) => {
    try {
      const res = await suppliersAPI.verifyDoc(selected.id, docType);
      toast.success('تم اعتماد المستند');
      setSavedAt({ ...savedAt, [docType]: '✓ تم الاعتماد' });
      refreshSelected(res.data);
    } catch (err) { toast.error(apiError(err, 'خطأ')); }
  };

  const docStatus = (d) => {
    if (!d.present) return { text: 'لم يُدخل', cls: 'bg-gray-100 text-gray-500' };
    if (d.expired) return { text: 'منتهي', cls: 'bg-red-100 text-red-700' };
    if (!d.is_verified) return { text: 'بانتظار الاعتماد', cls: 'bg-yellow-100 text-yellow-700' };
    if (d.expiring_soon) return { text: 'قارب على الانتهاء', cls: 'bg-orange-100 text-orange-700' };
    return { text: 'معتمد', cls: 'bg-green-100 text-green-700' };
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-800 flex items-center gap-2">
          <HiOutlineTruck className="text-bayan-green" /> الموردون
        </h1>
        <p className="text-gray-500 mt-1">يُعتمد المورّد بعد إدخال مستنداته المطلوبة ورفع صورها ومطابقتها: وثيقة التسجيل (سجل تجاري أو عمل حر، ولا شيء للفرد)، والشهادة الضريبية إن كان مسجلاً في الضريبة، والعنوان الوطني. أوامر الشراء للموردين المعتمدين فقط.</p>
      </div>

      {/* Add supplier */}
      {editable && <div className="bg-white rounded-xl border shadow-sm p-4 grid grid-cols-1 md:grid-cols-3 gap-3">
        <input value={newSupplier.name} onChange={(e) => setNewSupplier({ ...newSupplier, name: e.target.value })}
          placeholder="اسم المورّد" className="px-4 py-2 rounded-lg border border-gray-300 focus:ring-2 focus:ring-bayan-green outline-none text-right" />
        <input value={newSupplier.iban} onChange={(e) => setNewSupplier({ ...newSupplier, iban: e.target.value })}
          placeholder="الآيبان (اختياري)" dir="ltr" className="px-4 py-2 rounded-lg border border-gray-300 focus:ring-2 focus:ring-bayan-green outline-none" />
        <input value={newSupplier.payment_terms} onChange={(e) => setNewSupplier({ ...newSupplier, payment_terms: e.target.value })}
          placeholder="شروط الدفع (اختياري)" className="px-4 py-2 rounded-lg border border-gray-300 focus:ring-2 focus:ring-bayan-green outline-none text-right" />
        <select value={newSupplier.vat_registered} onChange={(e) => setNewSupplier({ ...newSupplier, vat_registered: e.target.value })}
          className="px-4 py-2 rounded-lg border border-gray-300 focus:ring-2 focus:ring-bayan-green outline-none bg-white">
          <option value="no">غير مسجل في ضريبة القيمة المضافة</option>
          <option value="yes">مسجل في ضريبة القيمة المضافة</option>
        </select>
        <select value={newSupplier.registration_type} onChange={(e) => setNewSupplier({ ...newSupplier, registration_type: e.target.value })}
          className="px-4 py-2 rounded-lg border border-gray-300 focus:ring-2 focus:ring-bayan-green outline-none bg-white">
          <option value="cr">سجل تجاري</option>
          <option value="freelance">وثيقة عمل حر</option>
          <option value="individual">فرد / أسرة منتجة (بدون سجل)</option>
        </select>
        <button onClick={createSupplier}
          className="flex items-center justify-center gap-2 bg-bayan-green hover:bg-bayan-dark text-white px-6 py-2 rounded-lg transition-all">
          <HiOutlinePlus /> إضافة
        </button>
      </div>}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Supplier list */}
        <div className="bg-white rounded-xl border shadow-sm overflow-hidden">
          <div className="px-4 py-3 bg-gray-50 border-b font-bold text-gray-800 flex items-center justify-between">
            <span>{showArchived ? 'المؤرشفون' : 'القائمة'} ({suppliers.length})</span>
            <button onClick={() => { setShowArchived(!showArchived); setSelected(null); }} className="text-sm font-normal text-bayan-green hover:underline">
              {showArchived ? '← الموردون النشطون' : 'عرض المؤرشفين'}
            </button>
          </div>
          {suppliers.length === 0 ? (
            <p className="p-4 text-gray-400 text-sm">لا يوجد موردون</p>
          ) : (
            <div className="divide-y">
              {suppliers.map((s) => (
                <div key={s.id}
                  onClick={() => selectSupplier(s.id)}
                  className={`px-4 py-3 flex items-center justify-between cursor-pointer hover:bg-gray-50 ${selected && selected.id === s.id ? 'bg-emerald-50' : ''}`}>
                  <div className="flex items-center gap-2">
                    {s.is_compliant
                      ? <HiOutlineCheckCircle className="text-green-600 text-xl" />
                      : <HiOutlineExclamationCircle className="text-red-500 text-xl" />}
                    <span className="text-gray-800">{s.name}</span>
                    <span className={`text-[11px] px-1.5 py-0.5 rounded ${s.vat_registered ? 'bg-blue-50 text-blue-700' : 'bg-gray-100 text-gray-500'}`}>
                      {s.vat_registered ? 'مسجل ضريبياً' : 'غير مسجل'}
                    </span>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className={`text-xs px-2 py-0.5 rounded-full ${s.is_compliant ? 'bg-green-100 text-green-700' : 'bg-red-100 text-red-700'}`}>
                      {s.is_compliant ? 'معتمد' : 'غير معتمد'}
                    </span>
                    {editable && showArchived && <button onClick={(e) => { e.stopPropagation(); restore(s); }} className="text-sm text-bayan-green hover:underline">استعادة</button>}
                    {editable && !showArchived && <button onClick={(e) => { e.stopPropagation(); deactivate(s.id); }} className="text-red-400 hover:text-red-600" title="حذف أو أرشفة">
                      <HiOutlineTrash />
                    </button>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Documents panel */}
        <div className="bg-white rounded-xl border shadow-sm overflow-hidden">
          <div className="px-4 py-3 bg-gray-50 border-b font-bold text-gray-800">
            {selected ? (
              <span className="flex items-center justify-between">
                <span>مستندات: {selected.name}</span>
                <button onClick={() => { setSelected(null); setSavedAt({}); }} className="text-sm font-normal bg-white border border-gray-300 hover:bg-gray-100 rounded-lg px-3 py-1">رجوع للقائمة</button>
              </span>
            ) : 'اختر مورّداً من القائمة لإدارة مستنداته'}
          </div>
          {selected && (
            <div className="p-4 space-y-4">
              <div className="rounded-lg border p-3 grid grid-cols-1 sm:grid-cols-2 gap-3 bg-gray-50/50">
                <label className="text-sm text-gray-600 space-y-1">
                  <span className="block">ضريبة القيمة المضافة</span>
                  <select value={selected.vat_registered ? 'yes' : 'no'} disabled={!editable}
                    onChange={(e) => updateStatus({ vat_registered: e.target.value === 'yes' })}
                    className="w-full px-3 py-2 rounded-lg border border-gray-300 bg-white">
                    <option value="no">غير مسجل — لا تُضاف ضريبة على مشترياته</option>
                    <option value="yes">مسجل — تُضاف 15% (ضريبة مدخلات)</option>
                  </select>
                </label>
                <label className="text-sm text-gray-600 space-y-1">
                  <span className="block">نوع التسجيل</span>
                  <select value={selected.registration_type || 'cr'} disabled={!editable}
                    onChange={(e) => updateStatus({ registration_type: e.target.value })}
                    className="w-full px-3 py-2 rounded-lg border border-gray-300 bg-white">
                    <option value="cr">سجل تجاري</option>
                    <option value="freelance">وثيقة عمل حر</option>
                    <option value="individual">فرد / أسرة منتجة (بدون سجل)</option>
                  </select>
                </label>
              </div>
              {selected.compliance.documents.map((d) => {
                const st = docStatus(d);
                const form = docForms[d.doc_type] || { number: '', expiry_date: '' };
                return (
                  <div key={d.doc_type} className="rounded-lg border p-3 space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-gray-800">{d.label}</span>
                      <span className={`text-xs px-2 py-0.5 rounded-full ${st.cls}`}>{st.text}</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <input value={form.number}
                        onChange={(e) => setDocForms({ ...docForms, [d.doc_type]: { ...form, number: e.target.value } })}
                        placeholder={`مثال ${DOC_HINT[d.doc_type]?.ph || ''}`} dir="ltr" disabled={!editable}
                        className="px-3 py-2 rounded border border-gray-300 outline-none text-sm text-left font-mono" />
                      <input type="date" value={form.expiry_date || ''} disabled={!editable} title="تاريخ الانتهاء"
                        onChange={(e) => setDocForms({ ...docForms, [d.doc_type]: { ...form, expiry_date: e.target.value } })}
                        className="px-3 py-2 rounded border border-gray-300 outline-none text-sm" dir="ltr" />
                    </div>
                    <p className="text-xs text-gray-400 -mt-2">{DOC_HINT[d.doc_type]?.rule} · تاريخ الانتهاء (يساراً) للتنبيه قبل انتهائه</p>
                    {editable && <div className="flex flex-wrap items-center gap-2">
                      <button onClick={() => saveDoc(d.doc_type)}
                        className="bg-gray-100 hover:bg-gray-200 text-gray-700 px-3 py-1.5 rounded text-sm">حفظ البيانات</button>
                      <label className="flex items-center gap-1 bg-gray-100 hover:bg-gray-200 text-gray-700 px-3 py-1.5 rounded text-sm cursor-pointer">
                        <HiOutlineUpload /> رفع ملف
                        <input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp" className="hidden"
                          onChange={(e) => uploadDoc(d.doc_type, e.target.files[0])} />
                      </label>
                      {d.file_url && (
                        <a href={d.file_url} target="_blank" rel="noopener noreferrer"
                          className="flex items-center gap-1 text-blue-600 hover:underline text-sm">
                          <HiOutlineDocumentText /> عرض الملف
                        </a>
                      )}
                      {d.present && !d.is_verified && (
                        <button onClick={() => verifyDoc(d.doc_type)} disabled={!d.number || !d.file_url}
                          title={!d.number || !d.file_url ? 'أدخل الرقم وارفع صورة المستند أولاً' : 'طابقت الرقم مع صورة المستند'}
                          className="bg-green-600 hover:bg-green-700 text-white px-3 py-1.5 rounded text-sm mr-auto disabled:opacity-40">اعتماد</button>
                      )}
                    </div>}
                    {(() => {
                      const need = [!d.number && 'الرقم', !d.file_url && 'صورة المستند', d.present && d.number && d.file_url && !d.is_verified && 'الاعتماد'].filter(Boolean);
                      return (
                        <p className={`text-xs ${savedAt[d.doc_type] ? 'text-emerald-700' : 'text-gray-500'}`}>
                          {savedAt[d.doc_type] || (d.is_verified && !d.expired ? 'مكتمل' : need.length ? `المتبقي: ${need.join('، ')}` : '')}
                        </p>
                      );
                    })()}
                  </div>
                );
              })}

              <div className={`rounded-lg p-3 text-sm font-medium ${selected.compliance.is_compliant ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'}`}>
                {selected.compliance.is_compliant
                  ? '✓ هذا المورّد معتمد ويمكن إصدار أوامر شراء له'
                  : '✗ هذا المورّد غير معتمد — لا يمكن إصدار أوامر شراء له حتى تكتمل مستنداته الثلاثة وتُعتمد'}
              </div>
              <p className="text-xs text-gray-500 leading-6">
                «اعتماد» يعني أنك طابقت الرقم مع صورة المستند. النظام يتحقق من <b>صيغة</b> الأرقام فقط (عدد الخانات وبدايتها)،
                ولا يتحقق من صحتها لدى وزارة التجارة أو هيئة الزكاة — الربط الرسمي (واثق) متاح لاحقاً كخدمة إضافية.
              </p>
            </div>
          )}
        </div>
      </div>
      {archiving && (
        <ArchiveDialog title="حذف أو أرشفة مورّد" name={archiving.name} noun="المورّد"
          loadUsage={() => suppliersAPI.usage(archiving.id)}
          onArchive={() => suppliersAPI.archive(archiving.id)}
          onDelete={() => suppliersAPI.delete(archiving.id)}
          onClose={() => setArchiving(null)}
          onDone={() => { if (selected && selected.id === archiving.id) setSelected(null); setArchiving(null); load(); }} />
      )}
    </div>
  );
}
