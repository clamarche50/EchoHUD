import assert from "node:assert/strict";
import test from "node:test";
import {isEvent} from "../src/ws_client.ts";
import {WorkspaceView} from "../src/workspace.ts";

test("reconnect, stale snapshots, revision conflicts and tombstones preserve local edits", () => {
  const view = new WorkspaceView();
  const card = {type:"card", card_id:"a", title:"Draft", body:"initial", choices:["Close"],
    editable:true, removed:false, revision:1};
  const frame = {type:"workspace_snapshot", version:1, epoch:"server", active:"one", seq:3,
    tasks:[{task_id:"one", title:"Task"}], cards:[card]};
  assert.equal(isEvent(frame), true);
  assert.equal(isEvent({...frame, cards:[{...card, revision:0}]}), false);
  view.snapshot(frame);
  view.edit(card, "my edits");
  view.disconnect();
  view.snapshot(frame);
  assert.equal(view.body(card), "my edits");
  const revised = {...card, card_id:"b", artifact_id:"a", revision:2, body:"other edit"};
  assert.equal(view.snapshot({...frame, seq:4, cards:[revised]}), true);
  assert.equal(view.snapshot(frame), false);
  assert.equal(view.conflicts()[0][1].body, "my edits");
  view.edit(revised, "second local draft");
  view.snapshot({...frame, seq:5, cards:[]});
  assert.deepEqual(view.conflicts().map(([, x]) => x.body), ["my edits","second local draft"]);
  view.snapshot({...frame, seq:6, active:"two", cards:[]});
  assert.equal(view.conflicts().length, 0);
  view.snapshot({...frame, seq:7, cards:[{...revised, body:"my edits"}]});
  assert.equal(view.conflicts().length, 0);
  assert.equal(view.body(revised), "second local draft");
});
