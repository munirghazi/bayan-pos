import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { HiOutlineExclamation } from 'react-icons/hi';
import { zatcaAPI } from '../services/api';

/** Admin-only reminder on the dashboard: Phase 2 documents not reported for 12 h, rejected
 *  documents, certificates about to expire. Silent when there is nothing to say. */
export default function ZatcaAlertBanner() {
  const [a, setA] = useState(null);
  const user = JSON.parse(localStorage.getItem('user') || '{}');
  useEffect(() => {
    if (user.role !== 'admin') return;
    zatcaAPI.alerts().then(({ data }) => setA(data)).catch(() => {});
  }, []);
  if (!a || !a.any) return null;
  const parts = [];
  if (a.overdue) parts.push(`${a.overdue} مستند لم يُبلَّغ لهيئة الزكاة منذ أكثر من 12 ساعة`);
  if (a.rejected) parts.push(`${a.rejected} مستند مرفوض`);
  if ((a.expiring_certificates || []).length) parts.push(`${a.expiring_certificates.length} شهادة صندوق تنتهي قريباً`);
  return (
    <div className="flex items-start gap-2 text-sm text-red-800 bg-red-50 border border-red-100 rounded-xl p-3">
      <HiOutlineExclamation className="text-lg shrink-0 mt-0.5" />
      <span className="flex-1">فاتورة (المرحلة الثانية): {parts.join('، ')}.</span>
      <Link to="/settings" className="font-medium underline whitespace-nowrap">المعالجة</Link>
    </div>
  );
}
