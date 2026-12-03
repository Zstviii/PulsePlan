const dashboardId = 'dashboard-content';
const calendarStatus = document.getElementById('calendar-status');
let calendarRequest;
const lockedForms = new Map();

function announceCalendarError() {
    let notice = document.getElementById('calendar-navigation-error');
    if (!notice) {
        notice = document.createElement('p');
        notice.id = 'calendar-navigation-error';
        notice.className = 'alert alert-danger';
        notice.setAttribute('role', 'alert');
        document.getElementById(dashboardId)?.before(notice);
    }
    notice.textContent = 'Не удалось обновить календарь. Проверьте соединение и попробуйте ещё раз.';
}

let previewTrigger;
const compactScreen = window.matchMedia('(max-width: 767px)');

function positionDayPreview(dialog) {
    if (!dialog?.open || !previewTrigger?.isConnected) return;
    // Mobile positioning is entirely handled by CSS (including rotation).
    dialog.style.removeProperty('left');
    dialog.style.removeProperty('top');
    if (compactScreen.matches) return;
    const anchor = previewTrigger.getBoundingClientRect();
    const {width, height} = dialog.getBoundingClientRect();
    const margin = 12;
    const left = Math.max(margin, Math.min(anchor.left + (anchor.width - width) / 2, window.innerWidth - width - margin));
    const below = anchor.bottom + 8;
    const above = anchor.top - height - 8;
    const top = below + height <= window.innerHeight - margin ? below : above;
    dialog.style.left = `${left}px`;
    dialog.style.top = `${Math.max(margin, Math.min(top, window.innerHeight - height - margin))}px`;
}

function openDayPreview(link) {
    const dialog = document.getElementById('calendar-day-preview');
    const template = document.getElementById(`calendar-preview-${link.dataset.calendarPreview}`);
    if (!dialog || !template || typeof dialog.showModal !== 'function') return false;
    if (dialog.open) dialog.close();
    previewTrigger = link;
    dialog.replaceChildren(template.content.cloneNode(true));
    dialog.showModal();
    positionDayPreview(dialog);
    return true;
}

function closeDayPreview() {
    const dialog = document.getElementById('calendar-day-preview');
    if (dialog?.open) dialog.close();
}

window.addEventListener('resize', () => positionDayPreview(document.getElementById('calendar-day-preview')));
window.addEventListener('popstate', closeDayPreview);

async function loadCalendar(url, pushHistory, source) {
    calendarRequest?.abort();
    const request = new AbortController();
    calendarRequest = request;
    const navigationUrl = new URL(url, location.href);
    const targetId = navigationUrl.hash.slice(1);
    document.getElementById('calendar-navigation-error')?.remove();
    try {
        const response = await fetch(navigationUrl, {signal: request.signal});
        if (response.redirected) {
            location.assign(response.url);
            return;
        }
        if (!response.ok) throw new Error('Calendar request failed');

        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        if (request.signal.aborted) return;
        const dashboard = page.getElementById(dashboardId);
        if (!dashboard) throw new Error('Calendar content is missing');

        const current = document.getElementById(dashboardId);
        closeDayPreview();
        current.replaceWith(dashboard);
        document.title = page.title;
        if (pushHistory && navigationUrl.href !== location.href) history.pushState({}, '', navigationUrl);
        const heading = document.getElementById('selected-day');
        calendarStatus.textContent = heading.textContent.trim();

        if (targetId) {
            const target = document.getElementById(targetId) || heading;
            target.focus({preventScroll: true});
            target.scrollIntoView({block: 'start'});
        } else if (source) {
            const controls = [...dashboard.querySelectorAll('.calendar-controls a')];
            const equivalent = controls.find(control => (
                control.getAttribute('aria-label') === source.getAttribute('aria-label')
                && control.textContent.trim() === source.textContent.trim()
            ));
            (equivalent || dashboard.querySelector('[aria-current="date"]'))?.focus({preventScroll: true});
        }
    } catch (error) {
        if (!request.signal.aborted) announceCalendarError();
    }
}

document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const dialog = document.getElementById('calendar-day-preview');
    if (event.target.closest('[data-close-calendar-preview]')) {
        closeDayPreview();
        return;
    }
    if (dialog?.open && event.target === dialog) {
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) closeDayPreview();
        return;
    }
    const link = event.target.closest('a');
    const dateLink = link?.matches('[data-calendar-preview]') ? link : (!link ? event.target.closest('[data-calendar-cell]')?.querySelector('[data-calendar-preview]') : null);
    if (dateLink) {
        event.preventDefault();
        if (!openDayPreview(dateLink)) loadCalendar(dateLink.href, true, dateLink);
    } else if (link?.matches('[data-calendar-navigation]')) {
        event.preventDefault();
        closeDayPreview();
        loadCalendar(link.href, true, link);
    }
});

window.addEventListener('popstate', () => {
    if (document.getElementById(dashboardId)) loadCalendar(location.href, false);
});

const modalElement = document.getElementById('deleteConfirmModal');
const deleteModal = new bootstrap.Modal(modalElement);
const confirmButton = document.getElementById('deleteConfirmButton');
let pendingDeletion;
let confirmedForm;

confirmButton.addEventListener('click', () => {
    if (!pendingDeletion) return;
    const {form, submitter} = pendingDeletion;
    pendingDeletion = null;
    deleteModal.hide();
    if (!form.isConnected) return;

    confirmedForm = form;
    form.requestSubmit(submitter || undefined);
    confirmedForm = null;
});

modalElement.addEventListener('hidden.bs.modal', () => {
    pendingDeletion?.submitter?.focus();
    pendingDeletion = null;
});

function lockForm(form, submitter, preserveSubmitter) {
    const buttons = Array.from(form.elements).filter(control =>
        !control.disabled && (control.type === 'submit' || control.type === 'image'));
    let submittedButton;
    if (preserveSubmitter && submitter?.name) {
        submittedButton = document.createElement('input');
        submittedButton.type = 'hidden';
        submittedButton.name = submitter.name;
        submittedButton.value = submitter.value;
        form.append(submittedButton);
    }
    buttons.forEach(button => { button.disabled = true; });
    form.setAttribute('aria-busy', 'true');
    lockedForms.set(form, {buttons, submittedButton});
}

function unlockForm(form) {
    const lock = lockedForms.get(form);
    if (!lock) return;
    lock.buttons.forEach(button => { button.disabled = false; });
    lock.submittedButton?.remove();
    form.removeAttribute('aria-busy');
    lockedForms.delete(form);
}

function showDownloadError(form, message) {
    let notice = form.querySelector('[data-download-error]');
    if (!notice) {
        notice = document.createElement('p');
        notice.dataset.downloadError = '';
        notice.className = 'alert alert-danger';
        notice.setAttribute('role', 'alert');
        form.prepend(notice);
    }
    notice.textContent = message;
}

async function downloadExport(form, data) {
    try {
        const response = await fetch(form.action, {method: 'POST', body: data});
        if (response.redirected && new URL(response.url).pathname !== location.pathname) {
            location.assign(response.url);
            return;
        }
        const disposition = response.headers.get('Content-Disposition');
        if (!response.ok || !disposition?.startsWith('attachment')) {
            const page = new DOMParser().parseFromString(await response.text(), 'text/html');
            const notice = page.querySelector('.app-main .alert-danger');
            showDownloadError(form, notice?.textContent.trim() || 'Не удалось сформировать файл.');
            return;
        }
        const downloadUrl = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = downloadUrl;
        link.download = disposition.match(/filename="([^"]+)"/)?.[1] || 'pulseplan_export';
        document.body.append(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
    } catch {
        showDownloadError(form, 'Не удалось скачать файл. Проверьте соединение и попробуйте ещё раз.');
    } finally {
        unlockForm(form);
    }
}

document.addEventListener('submit', event => {
    if (event.defaultPrevented) return;
    const form = event.target;
    const submitter = event.submitter;
    if (lockedForms.has(form)) {
        event.preventDefault();
        return;
    }
    if ((form.hasAttribute('data-delete-title') || form.hasAttribute('data-actuals-cancel')) && confirmedForm !== form) {
        event.preventDefault();
        pendingDeletion = {form, submitter};
        const cancelActuals = form.hasAttribute('data-actuals-cancel');
        document.getElementById('deleteConfirmTitle').textContent = cancelActuals ? 'Изменить статус тренировки' : 'Подтвердить удаление';
        confirmButton.textContent = cancelActuals ? 'Изменить статус' : 'Удалить';
        document.getElementById('deleteConfirmText').textContent = cancelActuals
            ? 'Отменить выполнение тренировки?' : 'Подтвердите удаление: ' + form.dataset.deleteTitle + '.';
        document.getElementById('deleteConfirmDetails').textContent = cancelActuals
            ? ' Результаты подходов и калории этой тренировки будут удалены. План упражнений сохранится.'
            : (form.dataset.deleteWarning ? ' ' + form.dataset.deleteWarning : '');
        deleteModal.show();
        return;
    }
    if (form.hasAttribute('data-download-form')) {
        event.preventDefault();
        form.querySelector('[data-download-error]')?.remove();
        const data = submitter ? new FormData(form, submitter) : new FormData(form);
        lockForm(form, submitter, false);
        downloadExport(form, data);
        return;
    }
    lockForm(form, submitter, true);
});

window.addEventListener('pageshow', () => {
    lockedForms.forEach((_, form) => unlockForm(form));
});

const formErrors = document.getElementById('form-errors');
if (formErrors && !document.querySelector('[autofocus]')) formErrors.focus();
document.querySelector('.entry-form-panel [aria-invalid="true"]')?.focus();

