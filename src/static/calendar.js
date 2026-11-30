/* All email/event strings enter the DOM through textContent. */
(() => {
  const byId = id => document.getElementById(id);
  const node = (tag, text, cls) => { const e=document.createElement(tag); if(text!==undefined)e.textContent=text; if(cls)e.className=cls; return e; };
  let data=null, month=null, selected=null, signature='';
  const dayKey = d => `${d.getUTCFullYear()}-${String(d.getUTCMonth()+1).padStart(2,'0')}-${String(d.getUTCDate()).padStart(2,'0')}`;
  function todayKey(zone) { const p=new Intl.DateTimeFormat('en-CA',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()); return ['year','month','day'].map(k=>p.find(x=>x.type===k).value).join('-'); }
  const offset = minutes => 'UTC'+(minutes<0?'−':'+')+String(Math.floor(Math.abs(minutes)/60)).padStart(2,'0')+':'+String(Math.abs(minutes)%60).padStart(2,'0');
  function clock(instant) { return new Intl.DateTimeFormat(undefined,{timeZone:data.settings.timezone,hour:'2-digit',minute:'2-digit',hourCycle:data.settings.time_format==='12'?'h12':'h23'}).format(new Date(instant)); }
  function eventsFor(key) { return data.events.filter(e=>e.start_local.slice(0,10)<=key && e.end_local.slice(0,10)>=key && !(e.end_local.slice(0,10)===key && e.end_local.slice(11,19)==='00:00:00')); }
  function render() {
    const settings=data.settings, today=todayKey(settings.timezone);
    if(!month){month=new Date(today.slice(0,7)+'-01T00:00:00Z'); selected=today;}
    byId('calendar-month').value=String(month.getUTCMonth());
    byId('calendar-year').value=String(month.getUTCFullYear());
    byId('calendar-zone').textContent=settings.timezone+' · '+(settings.time_format==='24'?'24-hour':'12-hour')+' display';
    const grid=byId('calendar-grid');grid.replaceChildren();grid.classList.toggle('schedule-mode',byId('calendar-mode').value==='schedule');
    const weekdays=settings.week_start==='monday'?['Mon','Tue','Wed','Thu','Fri','Sat','Sun']:['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
    if(byId('calendar-mode').value==='month')for(const label of weekdays)grid.append(node('div',label,'calendar-weekday'));
    const shift=(month.getUTCDay()+(settings.week_start==='monday'?6:0))%7;
    const first=new Date(month);first.setUTCDate(1-shift);
    if(byId('calendar-mode').value==='month')for(let i=0;i<42;i++){
      const d=new Date(first);d.setUTCDate(first.getUTCDate()+i);const key=dayKey(d);
      const cell=node('button',undefined,'calendar-day'+(d.getUTCMonth()!==month.getUTCMonth()?' outside':'')+(key===selected?' selected':'')+(key===today?' today':''));
      cell.type='button';cell.setAttribute('aria-label',key);cell.setAttribute('aria-pressed',String(key===selected));cell.append(node('span',d.getUTCDate(),'day-number'));
      const entries=eventsFor(key);
      if(entries.length){const dot=node('span',undefined,'event-dot');dot.setAttribute('aria-hidden','true');cell.append(dot);cell.setAttribute('aria-label',key+', '+entries.length+' events');}
      cell.onclick=()=>{selected=key;if(d.getUTCMonth()!==month.getUTCMonth() || d.getUTCFullYear()!==month.getUTCFullYear())month=new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth(),1));render();};grid.append(cell);
    }
    if(byId('calendar-mode').value==='schedule'){
      const last=new Date(month);last.setUTCMonth(last.getUTCMonth()+1);
      let count=0;
      for(let date=new Date(month);date<last;date.setUTCDate(date.getUTCDate()+1)){
        const key=dayKey(date), entries=eventsFor(key);if(!entries.length)continue;count++;
        const row=node('section',undefined,'schedule-row');const dateButton=node('button',new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',weekday:'short',timeZone:'UTC'}).format(date),'schedule-date');dateButton.onclick=()=>{selected=key;render();};row.append(dateButton);
        const list=node('div');for(const event of entries){const item=node('button',clock(event.start_utc)+' – '+clock(event.end_utc)+'  '+event.title,'schedule-event '+event.source);item.onclick=()=>openEvent(event);list.append(item);}row.append(list);grid.append(row);
      }
      if(!count)grid.append(node('p','No events this month.','blank-list'));
    }
    byId('agenda-date').textContent=new Intl.DateTimeFormat(undefined,{dateStyle:'full',timeZone:'UTC'}).format(new Date(selected+'T12:00:00Z'));
    const agenda=byId('agenda-events');agenda.replaceChildren();const entries=eventsFor(selected);
    if(!entries.length)agenda.append(node('p','No events scheduled.','hint'));
    for (const event of entries) {
      const row = node('button', undefined, 'agenda-event ' + event.source);
      row.type = 'button';
      row.setAttribute('aria-haspopup', 'dialog');
      row.append(node('span', event.title, 'agenda-event-title'),
        node('span', eventTime(event), 'agenda-event-time'));
      row.onclick = () => openEvent(event);
      agenda.append(row);
    }
  }
  function eventTime(event) {
    return clock(event.start_utc) + ' – ' + clock(event.end_utc);
  }

  const eventDialog = node('dialog', undefined, 'event-dialog');
  const eventTitle = node('h2');
  const eventDetails = node('div', undefined, 'event-details');
  const closeEvent = node('button', 'Close', 'quiet');
  eventTitle.id = 'expanded-event-title';
  eventDialog.setAttribute('aria-labelledby', eventTitle.id);
  closeEvent.type = 'button';
  closeEvent.onclick = () => eventDialog.close();
  eventDialog.append(eventTitle, eventDetails, closeEvent);
  document.body.append(eventDialog);

  function openEvent(event) {
    eventTitle.textContent = event.title;
    const startOffset = offset(event.start_offset_minutes);
    const endOffset = offset(event.end_offset_minutes);
    eventDetails.replaceChildren(
      node('p', eventTime(event)),
      node('p', event.start_local.slice(0, 10) + ' → ' + event.end_local.slice(0, 10)),
      node('p', data.settings.timezone + ' · ' + startOffset + (startOffset === endOffset ? '' : ' → ' + endOffset)),
      node('p', event.source === 'agent' ? 'Agent booking' : 'Calendar snapshot')
    );
    if (event.requester_email) eventDetails.append(node('p', event.requester_email));
    const utc = node('details');
    utc.append(node('summary', 'UTC times'), node('p', event.start_utc + ' → ' + event.end_utc));
    eventDetails.append(utc);
    eventDialog.showModal();
  }

  window.refreshCalendar=async()=>{const next=await api('/api/calendar');const sig=JSON.stringify(next);if(sig!==signature){data=next;signature=sig;render();}};
  function navigateMonth(year, index){
    if(!data || !Number.isInteger(year) || year<1900 || year>2200)return;
    const next=new Date(Date.UTC(year,index,1));
    if(next.getUTCFullYear()<1900 || next.getUTCFullYear()>2200)return;
    month=next;
    const previousDay=selected?Number(selected.slice(8,10)):1;
    const lastDay=new Date(Date.UTC(month.getUTCFullYear(),month.getUTCMonth()+1,0)).getUTCDate();
    selected=dayKey(new Date(Date.UTC(month.getUTCFullYear(),month.getUTCMonth(),Math.min(previousDay,lastDay))));
    render();
  }
  for(let i=0;i<12;i++){
    const option=node('option',new Intl.DateTimeFormat(undefined,{month:'long',timeZone:'UTC'}).format(new Date(Date.UTC(2026,i,1))));option.value=String(i);byId('calendar-month').append(option);
  }
  byId('calendar-month').onchange=()=>{if(month)navigateMonth(month.getUTCFullYear(),Number(byId('calendar-month').value));};
  byId('calendar-year').onchange=()=>{const field=byId('calendar-year');if(field.checkValidity() && month)navigateMonth(Number(field.value),month.getUTCMonth());else if(month)field.value=String(month.getUTCFullYear());};
  byId('calendar-prev').onclick=()=>{if(month)navigateMonth(month.getUTCFullYear(),month.getUTCMonth()-1);};
  byId('calendar-next').onclick=()=>{if(month)navigateMonth(month.getUTCFullYear(),month.getUTCMonth()+1);};
  byId('calendar-today').onclick=()=>{if(data){month=null;render();}};
  const settingsForm = byId('settings-form');
  const timeFormat = settingsForm.elements.namedItem('time_format');
  const timeFields = ['afternoon_start', 'afternoon_end'];
  let displayedFormat = '24';

  function formatHours(value, format) {
    if (format === '24') return value;
    const [hour, minutes] = value.split(':');
    return (Number(hour) % 12 || 12) + ':' + minutes + (Number(hour) < 12 ? ' AM' : ' PM');
  }

  function parseHours(value, format) {
    const match = value.trim().match(format === '12'
      ? /^(0?[1-9]|1[012]):([0-5][0-9])\s*(AM|PM)$/i
      : /^([01]?[0-9]|2[0-3]):([0-5][0-9])$/);
    if (!match) throw new Error(format === '12' ? 'Enter a time like 1:00 PM.' : 'Enter a time like 13:00.');
    let hour = Number(match[1]);
    if (format === '12') hour = hour % 12 + (match[3].toUpperCase() === 'PM' ? 12 : 0);
    return String(hour).padStart(2, '0') + ':' + match[2];
  }

  function displaySettingsTimes(values, format) {
    displayedFormat = format;
    for (const name of timeFields) settingsForm.elements.namedItem(name).value = formatHours(values[name], format);
    const range = byId('booking-range');
    range.textContent = formatHours(range.dataset.start, format) + ' – ' + formatHours(range.dataset.end, format);
    byId('time-format-hint').textContent = format === '12' ? 'Use hours, minutes, and AM or PM. Example: 1:00 PM.' : 'Use 24-hour time. Example: 13:00.';
  }

  function readSettingsTimes() {
    return Object.fromEntries(timeFields.map(name => [
      name, parseHours(settingsForm.elements.namedItem(name).value, displayedFormat),
    ]));
  }

  timeFormat.onchange = () => {
    try {
      displaySettingsTimes(readSettingsTimes(), timeFormat.value);
      byId('settings-feedback').textContent = '';
    } catch (error) {
      timeFormat.value = displayedFormat;
      byId('settings-feedback').textContent = error.message;
    }
  };

  window.loadCalendarSettings = async () => {
    try {
      const {settings, timezones} = await api('/api/settings');
      const options = timezones.includes(settings.timezone) ? timezones : [settings.timezone, ...timezones];
      byId('settings-timezone').replaceChildren(...options.map(zone => {
        const option = node('option', zone);
        option.value = zone;
        return option;
      }));
      byId('timezone-results').textContent = timezones.length + ' IANA timezones available.';
      for (const key of ['timezone', 'week_start', 'time_format']) settingsForm.elements.namedItem(key).value = settings[key];
      displaySettingsTimes(settings, settings.time_format);
      byId('settings-feedback').textContent = '';
    } catch (error) {
      byId('settings-feedback').textContent = 'Unable to load settings: ' + error.message;
    }
  };
  byId('calendar-mode').onchange=()=>{if(data)render();};
  settingsForm.onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    try {
      const payload = {...Object.fromEntries(new FormData(settingsForm)), ...readSettingsTimes()};
      await api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
      byId('settings-feedback').textContent = 'Settings saved.';
      signature = '';
      await window.refreshCalendar();
    } catch (error) {
      byId('settings-feedback').textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
})();
