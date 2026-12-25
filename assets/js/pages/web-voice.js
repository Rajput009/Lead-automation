(function (EQ) {
  'use strict';
  let stop = () => {};
  EQ.stopWebVoice = () => stop();
  window.addEventListener('pagehide', EQ.stopWebVoice);

  async function realtime(token, session) {
    const pc = new RTCPeerConnection();
    const audio = new Audio();
    const abort = new AbortController();
    let stream;
    session.close = () => {
      abort.abort();
      stream?.getTracks().forEach(t => t.stop());
      pc.close();
      audio.srcObject = null;
    };
    pc.ontrack = e => {
      if (session.done) return;
      audio.srcObject = e.streams[0];
      audio.play().catch(session.fail);
    };
    pc.onconnectionstatechange = () => {
      if (['failed', 'disconnected', 'closed'].includes(pc.connectionState)) session.fail();
    };
    stream = await navigator.mediaDevices.getUserMedia({audio:true});
    if (session.done) return session.close();
    const track = stream.getAudioTracks()[0];
    pc.addTrack(track, stream);
    session.mute = muted => { track.enabled = !muted; };
    const channel = pc.createDataChannel('oai-events');
    channel.onopen = () => {
      session.live();
      channel.send(JSON.stringify({type:'response.create'}));
    };
    channel.onclose = session.end;
    channel.onmessage = e => {
      const event = JSON.parse(e.data);
      if (event.type === 'error') session.fail();
      if (event.type === 'response.output_audio_transcript.done') session.line('AI', event.transcript);
      if (event.type === 'conversation.item.input_audio_transcription.completed') session.line('You', event.transcript);
    };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const answer = await fetch('https://api.openai.com/v1/realtime/calls', {
      method:'POST', body:offer.sdp, signal:abort.signal,
      headers:{Authorization:'Bearer ' + token, 'Content-Type':'application/sdp'}
    });
    if (!answer.ok) throw new Error();
    await pc.setRemoteDescription({type:'answer', sdp:await answer.text()});
  }

  async function connect(provider, credential, s) {
    if (provider === 'openai') return realtime(credential, s);
    if (provider === 'elevenlabs') {
      const {Conversation} = await import('https://esm.sh/@elevenlabs/client@0.12.2?bundle');
      if (s.done) return;
      const client = await Conversation.startSession({
        signedUrl:credential, connectionType:'websocket',
        onDisconnect:s.end, onError:s.fail,
        onMessage:({source,message}) => s.line(source === 'user' ? 'You' : 'AI', message)
      });
      s.close = () => client.endSession();
      if (s.done) return s.close();
      s.mute = muted => client.setMicMuted(muted);
      s.live();
      return;
    }
    const {RetellWebClient} = await import('https://esm.sh/retell-client-js-sdk@2.0.7?bundle');
    if (s.done) return;
    const client = new RetellWebClient();
    s.close = () => client.stopCall();
    s.mute = muted => muted ? client.mute() : client.unmute();
    client.on('call_started', s.live);
    client.on('call_ended', s.end);
    client.on('error', s.fail);
    client.on('update', ({transcript}) => {
      if (transcript) s.render(transcript.map(t => (t.role === 'agent' ? 'AI' : 'You') + ': ' + t.content));
    });
    await client.startCall({accessToken:credential});
    if (s.done) s.close();
  }

  EQ.webVoice = async lead => {
    const panel = document.getElementById('webVoicePanel');
    if (panel.childElementCount) return;
    stop();
    panel.innerHTML = `<section class="card-panel mb-16">
      <h2 class="section-title">Voice rehearsal</h2>
      <p class="field-help">Talk to the AI in this browser. No number is dialed. The provider receives your microphone audio. Use fictional details only.</p>
      <div class="d-flex flex-wrap gap-2">
        <select aria-label="Voice provider" class="form-select w-auto"></select>
        <button class="btn btn-primary" disabled>Start rehearsal</button>
        <button class="btn btn-light" hidden>Mute</button>
        <button class="btn btn-danger" hidden>End session</button>
      </div>
      <p class="field-help mt-2" role="status">Checking providers…</p>
      <div hidden><label class="form-label" for="voiceDraft">Transcript · edit before saving</label>
        <textarea class="form-control" rows="5" maxlength="4000" id="voiceDraft"></textarea>
        <button class="btn btn-light mt-2">Save internal note</button>
      </div></section>`;
    const [start,mute,end,save] = panel.querySelectorAll('button');
    const select = panel.querySelector('select'), draft = panel.querySelector('textarea');
    const status = panel.querySelector('[role=status]');
    const names = {retell:'Retell AI',elevenlabs:'ElevenLabs',openai:'OpenAI Realtime'};
    let options;
    try { options = await EQ.api.webVoice(lead.id); }
    catch (e) { status.textContent = e.message; return; }
    for (const key in names) select.add(new Option(names[key], key));
    select.value = Object.keys(names).find(k => options[k]) || 'retell';
    select.onchange = () => {
      start.disabled = !options[select.value];
      status.textContent = start.disabled ? 'Configure this provider on the server first.' : 'Ready · microphone permission required';
    };
    select.onchange();
    start.onclick = async () => {
      if (draft.value && !confirm('Discard the current draft and start again?')) return;
      const provider = select.value;
      draft.value = '';
      draft.readOnly = select.disabled = start.disabled = save.disabled = true;
      draft.parentElement.hidden = end.hidden = false;
      status.textContent = 'Connecting…';
      let lines = [], muted = false;
      const s = {
        live() {
          if (s.done) return;
          clearTimeout(timeout);
          mute.hidden = false;
          mute.textContent = 'Mute';
          status.textContent = 'Live · microphone on';
        },
        line(role, text) { s.render([...lines, role + ': ' + text]); },
        render(items) {
          if (s.done) return;
          lines = items;
          draft.value = lines.join('\n');
          draft.scrollTop = draft.scrollHeight;
        },
        end: () => finish('Session ended. Review your notes before saving.'),
        fail: () => finish('Connection failed. Check microphone permission and provider settings.')
      };
      const timeout = setTimeout(s.fail, 45000);
      function finish(message) {
        if (s.done) return;
        s.done = true;
        clearTimeout(timeout);
        mute.hidden = end.hidden = true;
        draft.readOnly = select.disabled = start.disabled = save.disabled = false;
        status.textContent = message;
        Promise.resolve().then(() => s.close?.()).catch(() => {
          status.textContent = 'Close this tab to release the microphone.';
        });
      }
      stop = end.onclick = s.end;
      mute.onclick = async () => {
        try {
          await s.mute(!muted);
          if (s.done) return;
          muted = !muted;
          mute.textContent = muted ? 'Unmute' : 'Mute';
          status.textContent = muted ? 'Live · muted' : 'Live · microphone on';
        } catch { s.fail(); }
      };
      save.onclick = async () => {
        if (!draft.value.trim() || draft.value.length > 4000) {
          status.textContent = 'Enter a note of up to 4,000 characters.';
          return;
        }
        save.disabled = start.disabled = draft.readOnly = select.disabled = true;
        try {
          await EQ.api.createCommunication(lead.id, {channel:'Note',direction:'Internal',status:'Logged',
            subject:names[provider] + ' voice rehearsal',body:draft.value.trim()});
          location.reload();
        } catch (e) {
          save.disabled = start.disabled = draft.readOnly = select.disabled = false;
          status.textContent = e.message;
        }
      };
      let result;
      try { result = await EQ.api.webVoice(lead.id, provider); }
      catch (e) { finish(e.message); return; }
      if (!s.done) connect(provider, result.credential, s).catch(s.fail);
    };
  };
})(window.EQ);
