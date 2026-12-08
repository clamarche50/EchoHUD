import assert from "node:assert/strict";
import test from "node:test";
import {Client, isEvent} from "../src/ws_client.ts";

test("typed grocery search is advertised only by a capable workspace", () => {
  const snapshot = {type:"workspace_snapshot", version:1, epoch:"e", seq:1, active:"a",
    tasks:[{task_id:"a",title:"Shopping"}], cards:[]};
  assert.equal(isEvent(snapshot), true);
  assert.equal(isEvent({...snapshot, grocery_search:true}), true);
  assert.equal(isEvent({...snapshot, grocery_search:"enabled"}), false);
  assert.equal(isEvent({...snapshot, task_work:true}), true);
  assert.equal(isEvent({...snapshot, task_work:"enabled"}), false);
});

test("negotiation survives reconnect and an older backend never receives new commands automatically", t => {
  const sockets = [];
  class Socket {
    static OPEN = 1;
    readyState = 1;
    sent = [];
    constructor(url) { this.url = url; sockets.push(this); }
    send(data) { this.sent.push(JSON.parse(data)); }
  }
  t.mock.timers.enable({apis: ["setTimeout"]});
  const original = {WebSocket: globalThis.WebSocket, window: globalThis.window};
  t.after(() => Object.assign(globalThis, original));
  Object.assign(globalThis, {WebSocket: Socket, window: globalThis});
  const received = [];
  let offline = 0;
  const client = new Client(event => received.push(event), () => offline++);
  client.connect();
  assert.equal(new URL(sockets[0].url).searchParams.get("audio_controls"), "1");
  assert.deepEqual(sockets[0].sent, []);
  const state = {type: "audio_controls", task_id: "t", turn_id: "r", generation_id: "g",
    audio_enabled: true, effects_held: false, can_listen: true};
  sockets[0].onmessage({data: JSON.stringify(state)});
  assert.deepEqual(received, [state]);
  assert.equal(isEvent({...state, generation_id: null}), false);
  client.send("stop_audio", {task_id: state.task_id, generation_id: state.generation_id});
  assert.deepEqual(sockets[0].sent[0].payload, {task_id: "t", generation_id: "g"});
  sockets[0].onclose();
  assert.equal(offline, 1);
  t.mock.timers.tick(249);
  assert.equal(sockets.length, 1);
  t.mock.timers.tick(1);
  assert.equal(sockets.length, 2);
  assert.deepEqual(sockets[1].sent, []);
  // A previous backend ignores query parameters and emits only its original state and cards.
  const legacy = {type:"state", state:"IDLE", detail:null, muted:false,
    wake_threshold:0.5, llm_model:"local-model"};
  const oldCard = {type:"card",card_id:"old",title:"Draft",body:"Original",
    choices:["Close"],editable:false,removed:false};
  sockets[1].onmessage({data:JSON.stringify(legacy)});
  sockets[1].onmessage({data:JSON.stringify(oldCard)});
  assert.deepEqual(received.slice(-2),[legacy,oldCard]);
  assert.deepEqual(sockets[1].sent,[]);
  assert.equal(client.send("card_choice",{card_id:"old",choice:"Close",text:""}),true);
  assert.equal(sockets[1].sent[0].action,"card_choice");
});

test("next-generation events mirror the backend wire format", () => {
  const reference = {type:"reference", kind:"window", label:"the active window"};
  assert.equal(isEvent(reference), true);
  assert.equal(isEvent({...reference, kind:"screen"}), false);
  const privacy = {type:"privacy", paused:false, recall:false, recall_days:7, moments:true,
    suggest_facts:true, follow_up:true, owner_lock:false, enrolled:false, enrolling:false,
    enrolment_script:"", facts:[{fact_id:"f1", text:"Dana is my manager", source:"typed", created:1.5}],
    routines:["Start my day"], detail:""};
  assert.equal(isEvent(privacy), true);
  assert.equal(isEvent({...privacy, facts:[{fact_id:"f1"}]}), false);
  assert.equal(isEvent({...privacy, recall_days:"7"}), false);
  const plan = {type:"confirmation_request", risk:"confirm", parameters:{}, action_id:"a",
    tool_name:"plan", summary:"s", attendees:null, voice_lock:true,
    steps:[{index:0, tool:"set_timer", summary:"Set a timer", risk:"safe", undoable:true}]};
  assert.equal(isEvent(plan), true);
  assert.equal(isEvent({...plan, steps:[{index:0, tool:"set_timer"}]}), false);
  assert.equal(isEvent({...plan, steps:undefined, voice_lock:undefined}), true);
});
