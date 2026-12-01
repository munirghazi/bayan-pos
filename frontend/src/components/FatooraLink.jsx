import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import {
  HiOutlineCheckCircle, HiOutlineXCircle, HiOutlineRefresh, HiOutlineLink,
  HiOutlineExclamation, HiOutlineTrash, HiOutlineInformationCircle,
} from 'react-icons/hi';
import { zatcaAPI, apiError } from '../services/api';
import { Badge, Button, Card, Field, Input, Modal, Select, Spinner } from './ui';

const STATUS = {
  active: { label: 'مربوط', tone: 'green' },
  compliance: { label: 'بانتظار اجتياز الفحص', tone: 'amber' },
  failed: { label: 'فشل الربط', tone: 'red' },
  new: { label: 'لم يكتمل', tone: 'gray' },
};
const ENV_SHORT = { simulation: 'محاكاة', production: 'إنتاج', sandbox: 'بيئة المطورين' };
const STEP_LABEL = {
  compliance_csid: 'شهادة الامتثال (رمز OTP)',
  check_invoice: 'فحص فاتورة مبسطة',
  check_credit: 'فحص إشعار دائن',
  check_debit: 'فحص إشعار مدين',
  production_csid: 'شهادة الإنتاج',
};

function fmtDate(iso) {
  if (!iso) return '—';
  try { return new Date(iso).toLocaleDateString('ar-SA-u-ca-gregory', { year: 'numeric', month: 'short', day: 'numeric' }); }
  catch { return iso.slice(0, 10); }
}

function Steps({ steps }) {
  if (!steps || !steps.length) return null;
  return (
    <ul className="space-y-2">
      {steps.map((s, i) => (
        <li key={i} className={`rounded-xl border p-3 ${s.ok ? 'border-emerald-100 bg-emerald-50/50' : 'border-red-100 bg-red-50/50'}`}>
          <div className="flex items-center gap-2 font-medium text-gray-800">
            {s.ok ? <HiOutlineCheckCircle className="text-emerald-600 text-lg" /> : <HiOutlineXCircle className="text-red-600 text-lg" />}
            {STEP_LABEL[s.step] || s.step}
            {s.status && <span className="text-xs text-gray-500" dir="ltr">{s.status}</span>}
          </div>
          {(s.errors || []).map((m, j) => <p key={`e${j}`} className="text-xs text-red-700 mt-1" dir="ltr">{m}</p>)}
          {(s.warnings || []).map((m, j) => <p key={`w${j}`} className="text-xs text-amber-700 mt-1" dir="ltr">{m}</p>)}
        </li>
      ))}
    </ul>
  );
}

function OnboardModal({ reg, environments, onClose, onDone }) {
  const unit = reg.unit;
  const canResume = unit && unit.pending && unit.pending_environment;
  const [env, setEnv] = useState(canResume ? unit.pending_environment : (unit?.environment === 'simulation' && unit?.status === 'active' ? 'production' : (unit?.environment || 'simulation')));
  const [otp, setOtp] = useState('');
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  const resume = canResume && env === unit.pending_environment && !otp;
  const needsOtp = env !== 'sandbox' && !resume;
  const blocked = busy || (needsOtp && !/^\d{6}$/.test(otp)) || (env === 'production' && !confirm);

  const run = async () => {
    setBusy(true);
    setResult(null);
    try {
      const { data } = await zatcaAPI.onboard(reg.id, { environment: env, otp: otp || null });
      setResult(data);
      if (data.success) toast.success('تم ربط الصندوق مع منصة فاتورة');
      else toast.error('لم يكتمل الربط — راجع النتيجة');
      onDone();
    } catch (e) {
      toast.error(apiError(e, 'تعذر الربط'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={`ربط «${reg.name}» مع منصة فاتورة`} size="lg" onClose={busy ? () => {} : onClose}
      footer={result?.success ? (
        <Button onClick={onClose}>تم</Button>
      ) : (
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>إغلاق</Button>
          <Button onClick={run} disabled={blocked} loading={busy} icon={<HiOutlineLink />}>
            {resume ? 'إكمال الربط' : 'ابدأ الربط'}
          </Button>
        </>
      )}>
      <div className="space-y-4">
        <Field label="البيئة">
          <Select value={env} onChange={(e) => { setEnv(e.target.value); setConfirm(false); }} disabled={busy}>
            {environments.map((e) => <option key={e.key} value={e.key}>{e.label}</option>)}
          </Select>
        </Field>

        {env !== 'sandbox' && (
          <div className="rounded-xl bg-blue-50 border border-blue-100 p-3 text-sm text-blue-900 space-y-1">
            <p className="font-medium flex items-center gap-1"><HiOutlineInformationCircle /> من أين أحصل على رمز OTP؟</p>
            <ol className="list-decimal pr-5 space-y-0.5">
              <li>ادخل بوابة فاتورة <span dir="ltr">fatoora.zatca.gov.sa</span> بحساب المنشأة في هيئة الزكاة.</li>
              <li>{env === 'simulation' ? 'اختر «بوابة المحاكاة» (Simulation).' : 'ابقَ في البوابة الأساسية (الإنتاج) — لا تستخدم بوابة المحاكاة.'}</li>
              <li>اختر «تهيئة وحدة / جهاز جديد» (Onboard new solution unit) وأنشئ رمزاً واحداً.</li>
              <li>أدخله هنا مباشرة؛ الرمز صالح لمدة قصيرة ويُستخدم مرة واحدة.</li>
            </ol>
          </div>
        )}
        {env === 'sandbox' && (
          <p className="text-sm text-gray-600 rounded-xl bg-gray-50 border p-3">
            بيئة المطورين للتجربة فقط: لا تحتاج رمزاً ولا تُسجّل شيئاً لدى الهيئة. استخدمها للتأكد من أن الخادم يصل إلى فاتورة وأن بيانات المنشأة مقبولة.
          </p>
        )}

        {canResume && env === unit.pending_environment && (
          <p className="text-sm text-amber-800 rounded-xl bg-amber-50 border border-amber-100 p-3">
            لديك محاولة سابقة حصلت على شهادة الامتثال. اترك الرمز فارغاً لإعادة الفحوص بنفس الشهادة، أو أدخل رمزاً جديداً للبدء من جديد.
          </p>
        )}

        {env !== 'sandbox' && (
          <Field label="رمز OTP" hint={resume ? 'اختياري — اتركه فارغاً لإكمال المحاولة السابقة' : '6 أرقام'}>
            <Input value={otp} inputMode="numeric" dir="ltr" maxLength={6} disabled={busy}
              onChange={(e) => setOtp(e.target.value.replace(/[٠-٩]/g, (c) => '٠١٢٣٤٥٦٧٨٩'.indexOf(c)).replace(/\D/g, ''))}
              placeholder="000000" className="text-center tracking-[0.5em] font-mono" />
          </Field>
        )}

        {env === 'production' && (
          <label className="flex items-start gap-2 text-sm text-gray-700 rounded-xl border border-red-100 bg-red-50/40 p-3">
            <input type="checkbox" className="mt-1" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} disabled={busy} />
            <span>
              أؤكد أن الربط في بيئة المحاكاة نجح، وأن بيانات المنشأة (الاسم، الرقم الضريبي، السجل، العنوان الوطني) مطابقة لسجلات الهيئة.
              {unit?.status === 'active' && unit?.environment === 'simulation' && ' سيبدأ الصندوق سلسلة فواتير جديدة في الإنتاج.'}
            </span>
          </label>
        )}

        {busy && (
          <div className="flex items-center gap-3 text-gray-600 text-sm">
            <Spinner /> جارٍ التواصل مع منصة فاتورة: شهادة الامتثال، ثم ثلاثة فحوص، ثم شهادة الإنتاج… قد يستغرق ذلك دقيقة.
          </div>
        )}

        {result && (
          <div className="space-y-2">
            <p className={`font-bold ${result.success ? 'text-emerald-700' : 'text-red-700'}`}>
              {result.success ? 'اكتمل الربط بنجاح' : 'لم يكتمل الربط'}
            </p>
            <Steps steps={result.steps} />
            {result.success && result.unit?.cert_expires_at && (
              <p className="text-sm text-gray-600">تنتهي الشهادة في {fmtDate(result.unit.cert_expires_at)}.</p>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}

export default function FatooraLink() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [target, setTarget] = useState(null);
  const [details, setDetails] = useState(null);

  const load = async () => {
    try {
      const { data } = await zatcaAPI.status();
      setData(data);
      return data;
    } catch (e) {
      toast.error(apiError(e, 'تعذر تحميل حالة الربط'));
      return null;
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); }, []);

  const reset = async (reg) => {
    if (!window.confirm(`حذف محاولة الربط غير المكتملة للصندوق «${reg.name}»؟`)) return;
    try {
      await zatcaAPI.reset(reg.id);
      toast.success('تم الحذف');
      load();
    } catch (e) { toast.error(apiError(e, 'تعذر الحذف')); }
  };

  if (loading) return <div className="flex justify-center py-16"><Spinner size={32} className="text-bayan-green" /></div>;
  if (!data) return null;
  const { seller, registers, environments } = data;

  return (
    <div className="space-y-6">
      <Card className="space-y-2">
        <h2 className="text-lg font-bold text-gray-800">الربط مع منصة فاتورة (المرحلة الثانية)</h2>
        <p className="text-sm text-gray-600 leading-7">
          كل صندوق بيع يُسجَّل لدى هيئة الزكاة والضريبة والجمارك كوحدة إصدار فواتير مستقلة، له شهادته وعدّاد فواتيره.
          يتم الربط على بيئة المحاكاة أولاً، ثم على الإنتاج.
        </p>
        <p className="text-sm text-amber-800 bg-amber-50 border border-amber-100 rounded-xl p-3 flex gap-2">
          <HiOutlineExclamation className="text-lg shrink-0 mt-0.5" />
          الربط وحده لا يغيّر الفواتير الحالية. توقيع الفواتير وإرسالها إلى المنصة يُفعَّل في التحديث القادم بعد نجاح الربط.
        </p>
      </Card>

      <Card className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="font-bold text-gray-800">بيانات البائع المطلوبة</h3>
          {seller.ready ? <Badge tone="green">مكتملة</Badge> : <Badge tone="red">غير مكتملة</Badge>}
        </div>
        {!seller.vat_enabled && (
          <p className="text-sm text-red-700">المنشأة غير مسجلة في ضريبة القيمة المضافة على المنصة — الربط مع فاتورة غير متاح.</p>
        )}
        <ul className="grid sm:grid-cols-2 gap-2">
          {seller.items.map((i) => (
            <li key={i.key} className="flex items-start gap-2 text-sm">
              {i.ok ? <HiOutlineCheckCircle className="text-emerald-600 text-lg shrink-0" /> : <HiOutlineXCircle className="text-red-600 text-lg shrink-0" />}
              <span>
                <span className="text-gray-700">{i.label}</span>
                {i.value ? <span className="text-gray-500"> — {i.value}</span> : null}
                {!i.ok && (
                  <span className="block text-xs text-gray-500">
                    {i.where === 'platform' ? 'يُعدَّل من إدارة المنصة (تواصل مع مزوّد الخدمة)' : 'يُعدَّل من تبويب «بيانات المنشأة»'}
                  </span>
                )}
              </span>
            </li>
          ))}
        </ul>
      </Card>

      <Card padded={false}>
        <div className="flex items-center justify-between px-5 py-4 border-b border-gray-100">
          <h3 className="font-bold text-gray-800">الصناديق</h3>
          <Button variant="secondary" size="sm" icon={<HiOutlineRefresh />} onClick={load}>تحديث</Button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-gray-500">
              <tr>
                <th className="text-right px-4 py-3 font-medium">الصندوق</th>
                <th className="text-right px-4 py-3 font-medium">الفرع</th>
                <th className="text-right px-4 py-3 font-medium">الحالة</th>
                <th className="text-right px-4 py-3 font-medium">البيئة</th>
                <th className="text-right px-4 py-3 font-medium">انتهاء الشهادة</th>
                <th className="text-right px-4 py-3 font-medium">عدّاد الفواتير</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody>
              {registers.map((r) => {
                const u = r.unit;
                const st = u ? STATUS[u.status] : null;
                return (
                  <tr key={r.id} className="border-t border-gray-100 align-top">
                    <td className="px-4 py-3">
                      <div className="font-medium text-gray-800">{r.name}{!r.is_active && <span className="text-xs text-gray-400"> (موقوف)</span>}</div>
                      {u && <div className="text-xs text-gray-400 font-mono" dir="ltr">{u.common_name}</div>}
                    </td>
                    <td className="px-4 py-3 text-gray-600">{r.location_name || '—'}</td>
                    <td className="px-4 py-3 space-y-1">
                      {st ? <Badge tone={st.tone}>{st.label}</Badge> : <Badge>غير مربوط</Badge>}
                      {u?.renewal_due && <div><Badge tone="amber">جدّد الشهادة</Badge></div>}
                      {u?.last_error && (
                        <button className="block text-xs text-red-600 underline text-right" onClick={() => setDetails(r)}>
                          {u.status === 'active' ? 'فشلت آخر محاولة تجديد — التفاصيل' : 'التفاصيل'}
                        </button>
                      )}
                    </td>
                    <td className="px-4 py-3 text-gray-600">{u ? ENV_SHORT[u.environment] : '—'}</td>
                    <td className="px-4 py-3 text-gray-600">
                      {u?.cert_expires_at ? <>{fmtDate(u.cert_expires_at)}<div className="text-xs text-gray-400">بعد {u.days_to_expiry} يوماً</div></> : '—'}
                    </td>
                    <td className="px-4 py-3 text-gray-600 font-mono">{u?.status === 'active' ? u.icv : '—'}</td>
                    <td className="px-4 py-3">
                      <div className="flex gap-2 justify-end">
                        <Button size="sm" disabled={!seller.ready || !r.is_active} onClick={() => setTarget(r)}
                          variant={u?.status === 'active' ? 'secondary' : 'primary'}>
                          {!u ? 'ربط' : u.status === 'active'
                            ? (u.environment === 'simulation' ? 'ربط الإنتاج / تجديد' : 'تجديد الشهادة')
                            : (u.pending ? 'إكمال الربط' : 'إعادة المحاولة')}
                        </Button>
                        {u && u.status !== 'active' && (
                          <Button size="sm" variant="danger" onClick={() => reset(r)} icon={<HiOutlineTrash />} aria-label="حذف المحاولة" />
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      {target && (
        <OnboardModal reg={target} environments={environments}
          onClose={() => setTarget(null)}
          onDone={async () => {
            const fresh = await load();
            const r = fresh?.registers.find((x) => x.id === target.id);
            if (r) setTarget((t) => (t ? { ...t, unit: r.unit } : t));
          }} />
      )}

      {details && (
        <Modal title={`آخر نتيجة — ${details.name}`} size="lg" onClose={() => setDetails(null)}>
          <div className="space-y-3">
            <p className="text-sm text-red-700" dir="auto">{details.unit.last_error}</p>
            <Steps steps={details.unit.last_result} />
          </div>
        </Modal>
      )}
    </div>
  );
}
