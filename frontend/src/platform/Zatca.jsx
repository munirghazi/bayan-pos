import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Badge, Card, PageHeader, Spinner } from '../components/ui';
import { platformAPI, errMsg } from './api';

const ENV = { production: 'إنتاج', simulation: 'محاكاة', sandbox: 'مطورين' };
const d = (iso) => (iso ? new Date(iso).toLocaleString('ar-SA-u-ca-gregory', { dateStyle: 'medium', timeStyle: 'short' }) : '—');

/** ZATCA Phase 2 across all tenants: switch, units, unreported / overdue / rejected documents. */
export default function Zatca() {
  const [rows, setRows] = useState(null);
  const load = () => platformAPI.zatca().then((r) => setRows(r.data)).catch((e) => toast.error(errMsg(e)));
  useEffect(() => { load(); const t = setInterval(load, 60000); return () => clearInterval(t); }, []);
  const issues = (rows || []).filter((r) => r.alerts.any).length;

  return (
    <div>
      <PageHeader title="فاتورة — المرحلة الثانية" subtitle="حالة الربط والإبلاغ لكل منشأة (تُحدَّث كل دقيقة)" />
      {rows && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-5">
          {[['منشآت مربوطة', rows.length], ['المرحلة الثانية مفعّلة', rows.filter((r) => r.phase2).length],
            ['بانتظار الإبلاغ', rows.reduce((a, r) => a + r.alerts.waiting, 0)], ['منشآت تحتاج متابعة', issues]]
            .map(([l, v]) => (
              <Card key={l} className="!p-4"><div className="text-xs text-slate-500">{l}</div>
                <div className={`text-2xl font-bold mt-1 ${l === 'منشآت تحتاج متابعة' && v ? 'text-red-600' : 'text-slate-800'}`}>{v}</div></Card>
            ))}
        </div>
      )}
      <Card padded={false}>
        {!rows ? <div className="flex justify-center py-16"><Spinner size={28} /></div> : rows.length === 0 ? (
          <p className="p-6 text-slate-500 text-sm">لا توجد منشأة ربطت صناديقها بمنصة فاتورة بعد.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-slate-500">
                <tr>
                  {['المنشأة', 'المرحلة الثانية', 'الصناديق المربوطة', 'أقرب انتهاء شهادة', 'المستندات', 'آخر إبلاغ', 'تنبيهات'].map((h) => (
                    <th key={h} className="text-right font-medium px-4 py-3 whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100 align-top">
                    <td className="px-4 py-3"><Link to={`/tenants/${r.id}`} className="font-medium text-slate-800 hover:underline">{r.name}</Link>
                      <div className="text-xs text-slate-400" dir="ltr">{r.slug}</div></td>
                    <td className="px-4 py-3">{r.phase2 ? <Badge tone="green">مفعّلة</Badge> : <Badge>غير مفعّلة</Badge>}
                      {r.since && <div className="text-xs text-slate-400 mt-1">{d(r.since)}</div>}</td>
                    <td className="px-4 py-3">{r.units.active} / {r.units.total}
                      <div className="text-xs text-slate-500">{Object.entries(r.units.by_environment).map(([k, v]) => `${ENV[k] || k}: ${v}`).join(' · ') || '—'}</div></td>
                    <td className="px-4 py-3 whitespace-nowrap">{r.units.next_expiry ? <>{d(r.units.next_expiry)}<div className="text-xs text-slate-400">{r.units.next_expiry_register}</div></> : '—'}</td>
                    <td className="px-4 py-3 text-xs space-y-0.5 whitespace-nowrap">
                      <div>مُبلَّغ: {(r.documents.reported || 0) + (r.documents.warning || 0)}</div>
                      <div>بانتظار: {r.alerts.waiting}</div>
                      <div className={r.alerts.rejected ? 'text-red-600' : ''}>مرفوض: {r.alerts.rejected}</div>
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">{d(r.last_reported_at)}</td>
                    <td className="px-4 py-3 text-xs space-y-1">
                      {!r.alerts.any && <Badge tone="green">لا شيء</Badge>}
                      {r.alerts.overdue > 0 && <div className="text-red-600">{r.alerts.overdue} متأخر &gt; 12 ساعة (أقدم {r.alerts.oldest_waiting_hours} س)</div>}
                      {r.alerts.rejected > 0 && <div className="text-red-600">{r.alerts.rejected} مرفوض</div>}
                      {r.alerts.expiring_certificates.map((c) => <div key={c.register} className="text-amber-700">شهادة «{c.register}» تنتهي {d(c.expires_at)}</div>)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <p className="text-xs text-slate-400 mt-3">مستندات بيئة المطورين لا تدخل في الأعداد ولا التنبيهات. الإرسال التلقائي: خدمة bayan-zatca-report.timer كل 5 دقائق.</p>
    </div>
  );
}
