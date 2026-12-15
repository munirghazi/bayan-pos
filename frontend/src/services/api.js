import axios from 'axios';

const API_BASE = '/api';

const api = axios.create({
  baseURL: API_BASE,
  withCredentials: true, // send the httpOnly session cookie
});

// Handle 401 responses
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      localStorage.removeItem('token');
      localStorage.removeItem('user');
      localStorage.removeItem('tenant_name');
      localStorage.removeItem('tenant_slug');
      localStorage.removeItem('tenant_logo');
      if (window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  }
);

// ===================== Auth =====================
export const authAPI = {
  login: (username, password, tenant) => api.post('/auth/login', { username, password, tenant }),
  logout: () => api.post('/auth/logout'),
  getMe: () => api.get('/auth/me'),
  changePassword: (data) => api.post('/auth/change-password', data),
  getCapabilities: () => api.get('/auth/capabilities'),
  getUsers: () => api.get('/auth/users'),
  getPermissions: () => api.get('/auth/permissions'),
  createUser: (data) => api.post('/auth/users', data),
  updateUser: (id, data) => api.put(`/auth/users/${id}`, data),
  deleteUser: (id) => api.delete(`/auth/users/${id}`),
};

// ===================== Products =====================
export const productsAPI = {
  ensureBarcodes: (product_ids) => api.post('/products/ensure-barcodes', { product_ids }),
  getAll: () => api.get('/products/'),
  getAllAdmin: (includeInactive = false) => api.get('/products/all' + (includeInactive ? '?include_inactive=true' : '')),
  usage: (id) => api.get(`/products/${id}/usage`),
  archive: (id) => api.post(`/products/${id}/archive`),
  restore: (id) => api.post(`/products/${id}/restore`),
  get: (id) => api.get(`/products/${id}`),
  create: (data) => api.post('/products/', data),
  update: (id, data) => api.put(`/products/${id}`, data),
  delete: (id) => api.delete(`/products/${id}`),
  uploadImage: (file) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post('/products/upload-image', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  updateStock: (id, quantity) => api.put(`/products/${id}/stock?quantity=${quantity}`),
  getCategories: () => api.get('/products/categories'),
  createCategory: (data) => api.post('/products/categories', data),
  updateCategory: (id, data) => api.put(`/products/categories/${id}`, data),
  deleteCategory: (id) => api.delete(`/products/categories/${id}`),
};

// ===================== Sales =====================
export const salesAPI = {
  create: (data, idemKey) => api.post('/sales/', data, idemKey ? { headers: { 'Idempotency-Key': idemKey } } : undefined),
  getAll: (skip = 0, limit = 50) => api.get(`/sales/?skip=${skip}&limit=${limit}`),
  get: (id) => api.get(`/sales/${id}`),
  getByNumber: (number) => api.get(`/sales/by-number/${encodeURIComponent(number)}`),
  search: (params) => api.get('/sales/search', { params }),
};

// ===================== Donations =====================
export const donationsAPI = {
  create: (data, idemKey) => api.post('/donations/', data, idemKey ? { headers: { 'Idempotency-Key': idemKey } } : undefined),
  getAll: (skip = 0, limit = 50) => api.get(`/donations/?skip=${skip}&limit=${limit}`),
  get: (id) => api.get(`/donations/${id}`),
  void: (id, reason) => api.post(`/donations/${id}/void`, { reason }),
};

// ===================== Reports centre (2n) =====================
export const reportCenterAPI = {
  catalog: () => api.get('/reports/center/catalog'),
  options: () => api.get('/reports/center/options'),
  run: (key, params) => api.get(`/reports/center/run/${key}`, { params }),
  exportFile: (key, params, format) =>
    api.get(`/reports/center/export/${key}`, { params: { ...params, format }, responseType: 'blob' }),
  schedules: () => api.get('/reports/center/schedules'),
  createSchedule: (data) => api.post('/reports/center/schedules', data),
  updateSchedule: (id, data) => api.put(`/reports/center/schedules/${id}`, data),
  deleteSchedule: (id) => api.delete(`/reports/center/schedules/${id}`),
  sendNow: (id) => api.post(`/reports/center/schedules/${id}/send-now`),
};

// ===================== Reports =====================
export const reportsAPI = {
  getDashboard: () => api.get('/reports/dashboard'),
  getSalesReport: (startDate, endDate) => {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);
    return api.get(`/reports/sales-report?${params}`);
  },
  getDonationsReport: (startDate, endDate) => {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);
    return api.get(`/reports/donations-report?${params}`);
  },
};

// ===================== Settings =====================
export const settingsAPI = {
  getTenant: () => api.get('/settings/tenant'),
  updateTenant: (data) => api.put('/settings/tenant', data),
  uploadLogo: (file) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post('/settings/upload-logo', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  getLogo: () => api.get('/settings/logo'),
};

// ===================== Locations & Registers =====================
export const locationsAPI = {
  getAll: () => api.get('/locations/'),
  create: (data) => api.post('/locations/', data),
  update: (id, data) => api.put(`/locations/${id}`, data),
  delete: (id) => api.delete(`/locations/${id}`),
};

export const registersAPI = {
  getAll: (locationId) => api.get('/registers/' + (locationId ? `?location_id=${locationId}` : '')),
  create: (data) => api.post('/registers/', data),
  update: (id, data) => api.put(`/registers/${id}`, data),
  delete: (id) => api.delete(`/registers/${id}`),
  zreport: (id) => api.get(`/registers/${id}/z-report`),
  close: (id, data) => api.post(`/registers/${id}/close`, data),
  closings: (id) => api.get(`/registers/${id}/closings`),
  currentSession: (id) => api.get(`/registers/${id}/sessions/current`),
  session: (id, closingId) => api.get(`/registers/${id}/sessions/${closingId}`),
};

export const customersAPI = {
  getAll: (q) => api.get('/customers/' + (q ? `?q=${encodeURIComponent(q)}` : '')),
  get: (id) => api.get(`/customers/${id}`),
  create: (data) => api.post('/customers/', data),
  update: (id, data) => api.put(`/customers/${id}`, data),
  delete: (id) => api.delete(`/customers/${id}`),
};

// Extracts a human-readable message from an axios error:
// - string detail (our HTTPException messages)
// - list detail (FastAPI 422 validation) -> joined field messages
// - no response (dropped connection / server down) -> clear connectivity message
export const privacyAPI = {
  exportCustomer: (id) => api.get(`/privacy/customer/${id}/export`),
  eraseCustomer: (id) => api.post(`/privacy/customer/${id}/erase`),
  eraseDonor: (name) => api.post('/privacy/donor/erase', { name }),
  retentionPreview: (months) => api.get('/privacy/retention/preview' + (months ? `?months=${months}` : '')),
  retentionApply: (months) => api.post('/privacy/retention/apply' + (months ? `?months=${months}` : '')),
};

export const consignmentAPI = {
  getConsignors: () => api.get('/consignment/consignors'),
  createConsignor: (data) => api.post('/consignment/consignors', data),
  updateConsignor: (id, data) => api.put(`/consignment/consignors/${id}`, data),
  deleteConsignor: (id) => api.delete(`/consignment/consignors/${id}`),
  createIntake: (data) => api.post('/consignment/intake', data),
  getStock: (consignorId) => api.get('/consignment/stock' + (consignorId ? `?consignor_id=${consignorId}` : '')),
  getStatement: (id, params) => api.get(`/consignment/consignors/${id}/statement`, { params }),
  createPayout: (data) => api.post('/consignment/payout', data),
  getReport: () => api.get('/consignment/report'),
  lookup: (code) => api.get(`/consignment/lookup?code=${encodeURIComponent(code)}`),
  returnItem: (data) => api.post('/consignment/return', data),
  getAging: () => api.get('/consignment/aging'),
  importPreview: (file, mapping) => {
    const fd = new FormData();
    fd.append('file', file);
    if (mapping) fd.append('mapping', JSON.stringify(mapping));
    return api.post('/consignment/import/preview', fd);
  },
  importCommit: (data) => api.post('/consignment/import/commit', data),
  changePrice: (id, data) => api.put(`/consignment/items/${id}/price`, data),
  priceHistory: (id) => api.get(`/consignment/items/${id}/price-history`),
  pricesPreview: (file, options, mapping) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('options', JSON.stringify(options || {}));
    if (mapping) fd.append('mapping', JSON.stringify(mapping));
    return api.post('/consignment/prices/preview', fd);
  },
  pricesCommit: (data) => api.post('/consignment/prices/commit', data),
};

export const returnsAPI = {
  getForSale: (saleId) => api.get(`/returns/sale/${saleId}`),
  getForInvoice: (number) => api.get(`/returns/invoice/${encodeURIComponent(number)}`),
  getAll: () => api.get('/returns/'),
  get: (id) => api.get(`/returns/${id}`),
  create: (data) => api.post('/returns/', data),
};

// ===================== Transfer proofs & drafts (Release 1.1) =====================
export const proofsAPI = {
  upload: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return api.post('/payment-proofs/', fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  file: (id) => api.get(`/payment-proofs/${id}/file`, { responseType: 'blob' }),
};

export const draftsAPI = {
  list: (kind) => api.get(`/drafts/${kind ? `?kind=${kind}` : ''}`),
  createSale: (data) => api.post('/drafts/sale', data),
  createDonation: (data) => api.post('/drafts/donation', data),
  issue: (id, data) => api.post(`/drafts/${id}/issue`, data),
  cancel: (id, reason) => api.post(`/drafts/${id}/cancel`, { reason }),
};

export const deliveryAPI = {
  status: () => api.get('/delivery/status'),
  sendEmail: (data) => api.post('/delivery/email', data),
};

export const suppliersAPI = {
  getAll: (q, archived = false) => api.get('/suppliers/', { params: { q: q || undefined, archived: archived || undefined } }),
  usage: (id) => api.get(`/suppliers/${id}/usage`),
  archive: (id) => api.post(`/suppliers/${id}/archive`),
  restore: (id) => api.post(`/suppliers/${id}/restore`),
  get: (id) => api.get(`/suppliers/${id}`),
  create: (data) => api.post('/suppliers/', data),
  update: (id, data) => api.put(`/suppliers/${id}`, data),
  delete: (id) => api.delete(`/suppliers/${id}`),
  compliance: (id) => api.get(`/suppliers/${id}/compliance`),
  upsertDoc: (id, data) => api.put(`/suppliers/${id}/document`, data),
  uploadDoc: (id, docType, file) => {
    const fd = new FormData();
    fd.append('doc_type', docType);
    fd.append('file', file);
    return api.post(`/suppliers/${id}/document/upload`, fd, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  verifyDoc: (id, docType) => api.put(`/suppliers/${id}/document/${docType}/verify`),
  deleteDoc: (id, docType) => api.delete(`/suppliers/${id}/document/${docType}`),
};

export const uomAPI = {
  categories: () => api.get('/uom/categories'),
  createCategory: (data) => api.post('/uom/categories', data),
  updateCategory: (id, data) => api.put(`/uom/categories/${id}`, data),
  deleteCategory: (id) => api.delete(`/uom/categories/${id}`),
  units: (categoryId) => api.get('/uom/units' + (categoryId ? `?category_id=${categoryId}` : '')),
  createUnit: (data) => api.post('/uom/units', data),
  updateUnit: (id, data) => api.put(`/uom/units/${id}`, data),
  deleteUnit: (id) => api.delete(`/uom/units/${id}`),
  convert: (qty, from_uom, to_uom) => api.get(`/uom/convert?qty=${qty}&from_uom=${from_uom}&to_uom=${to_uom}`),
};

export const stockAPI = {
  stockIn: (data) => api.post('/stock/in', data),
  adjust: (data) => api.post('/stock/adjust', data),
  movements: (productId) => api.get('/stock/movements' + (productId ? `?product_id=${productId}` : '')),
};

export const purchaseOrdersAPI = {
  getAll: (status) => api.get('/purchase-orders/' + (status ? `?status=${status}` : '')),
  get: (id) => api.get(`/purchase-orders/${id}`),
  create: (data) => api.post('/purchase-orders/', data),
  update: (id, data) => api.put(`/purchase-orders/${id}`, data),
  submit: (id) => api.post(`/purchase-orders/${id}/submit`),
  approve: (id) => api.post(`/purchase-orders/${id}/approve`),
  cancel: (id) => api.post(`/purchase-orders/${id}/cancel`),
  delete: (id) => api.delete(`/purchase-orders/${id}`),
};

export const goodsReceiptsAPI = {
  create: (data) => api.post('/goods-receipts/', data),
  getAll: (poId) => api.get('/goods-receipts/' + (poId ? `?po_id=${poId}` : '')),
  get: (id) => api.get(`/goods-receipts/${id}`),
};

// ===================== ZATCA Phase 2 (Fatoora) =====================
export const zatcaAPI = {
  status: () => api.get('/zatca/status'),
  onboard: (registerId, data) => api.post(`/zatca/registers/${registerId}/onboard`, data),
  reset: (registerId) => api.post(`/zatca/registers/${registerId}/reset`),
  setPhase2: (enabled) => api.post('/zatca/phase2', { enabled }),
  documents: (status, includeSandbox) => api.get('/zatca/documents', { params: { status: status || undefined, limit: 50, include_sandbox: includeSandbox || undefined } }),
  reportNow: () => api.post('/zatca/report-now'),
  retry: (id) => api.post(`/zatca/documents/${id}/retry`),
  alerts: () => api.get('/zatca/alerts'),
};

export function apiError(err, fallback = 'حدث خطأ') {
  if (err && err.response) {
    const d = err.response.data && err.response.data.detail;
    if (typeof d === 'string' && d) return d;
    if (Array.isArray(d) && d.length) {
      return d.map((x) => (x && x.msg) ? x.msg : (typeof x === 'string' ? x : JSON.stringify(x))).join('، ');
    }
    return `${fallback} (${err.response.status})`;
  }
  return 'تعذّر الاتصال بالخادم، تأكد من تشغيله وأعد المحاولة';
}

export default api;
