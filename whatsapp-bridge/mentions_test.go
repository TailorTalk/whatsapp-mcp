package main

import (
	"database/sql"
	"testing"
	"time"

	waProto "go.mau.fi/whatsmeow/binary/proto"
	"go.mau.fi/whatsmeow/proto/waCommon"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	"google.golang.org/protobuf/proto"
)

func TestMentionsOwnAccount(t *testing.T) {
	// Store.ID carries our device suffix; only the user part identifies the account.
	ownPN := types.JID{User: selfPhone.User, Device: 7, Server: types.DefaultUserServer}
	ownLID := types.JID{User: selfLID.User, Device: 7, Server: types.HiddenUserServer}
	for _, test := range []struct {
		name      string
		mentioned []string
		pn        *types.JID
		lid       types.JID
		want      bool
	}{
		{"phone JID", []string{phonePN.String(), selfPhone.String()}, &ownPN, ownLID, true},
		{"LID", []string{selfLID.String()}, &ownPN, ownLID, true},
		{"device-suffixed phone JID", []string{selfPhone.User + ":12@s.whatsapp.net"}, &ownPN, ownLID, true},
		{"agent and device suffixed phone JID", []string{selfPhone.User + ".0:3@s.whatsapp.net"}, &ownPN, ownLID, true},
		{"device-suffixed LID", []string{selfLID.User + ":3@lid"}, &ownPN, ownLID, true},
		{"LID without a known phone JID", []string{selfLID.String()}, nil, ownLID, true},
		{"someone else", []string{phonePN.String(), phoneLID.String()}, &ownPN, ownLID, false},
		{"our phone user on the LID server", []string{selfPhone.User + "@lid"}, &ownPN, ownLID, false},
		{"no mentions", nil, &ownPN, ownLID, false},
		{"unparseable entries", []string{"", "a.b.c@s.whatsapp.net", "x:y@lid"}, &ownPN, ownLID, false},
		{"nil store IDs", []string{selfPhone.String(), selfLID.String()}, nil, types.EmptyJID, false},
	} {
		if got := mentionsOwnAccount(test.mentioned, test.pn, test.lid); got != test.want {
			t.Errorf("%s: got %v, want %v", test.name, got, test.want)
		}
	}
	if messageMentionsMe(nil, []string{selfPhone.String()}) {
		t.Error("nil client matched a mention")
	}
	if messageMentionsMe(newTestClient(&mockLIDStore{}), []string{selfPhone.String()}) {
		t.Error("unpaired client matched a mention")
	}
}

func queryMentionsMe(t *testing.T, ms *MessageStore, chatJID, id string) int {
	t.Helper()
	var flag int
	if err := ms.db.QueryRow("SELECT mentions_me FROM messages WHERE id = ? AND chat_jid = ?", id, chatJID).Scan(&flag); err != nil {
		t.Fatalf("query mentions_me for %s: %v", id, err)
	}
	return flag
}

func TestHandleMessage_FlagsMentionsOfOwnAccount(t *testing.T) {
	t.Setenv("WEBHOOK_ENABLED", "false")
	client := newTestClientWithSelf(&mockLIDStore{}, selfPhone)
	client.Store.LID = selfLID
	ms := newTestMessageStore(t)
	group := "120363000000000001@g.us"
	if err := ms.StoreChat(group, "Support", time.Now()); err != nil {
		t.Fatal(err)
	}
	groupJID, _ := types.ParseJID(group)
	send := func(id string, mentioned ...string) {
		handleMessage(client, ms, &events.Message{
			Info: types.MessageInfo{
				MessageSource: types.MessageSource{Chat: groupJID, Sender: phonePN, IsGroup: true},
				ID:            id,
				Timestamp:     time.Now(),
			},
			Message: &waProto.Message{ExtendedTextMessage: &waProto.ExtendedTextMessage{
				Text:        proto.String("@someone can you help?"),
				ContextInfo: &waProto.ContextInfo{MentionedJID: mentioned},
			}},
		}, testLogger())
	}
	send("mention-lid", selfLID.String())
	send("mention-other", phonePN.String())
	if queryMentionsMe(t, ms, group, "mention-lid") != 1 {
		t.Error("LID mention of our account was not flagged")
	}
	if queryMentionsMe(t, ms, group, "mention-other") != 0 {
		t.Error("mention of someone else was flagged")
	}
	// A later store of the same message without ContextInfo keeps the flag.
	if err := ms.StoreMessage("mention-lid", group, phonePN.User, "edited", time.Now(), false,
		"", "", "", nil, nil, nil, 0, "", false); err != nil {
		t.Fatal(err)
	}
	if queryMentionsMe(t, ms, group, "mention-lid") != 1 {
		t.Error("re-store without a mention cleared the flag")
	}
}

func TestHandleHistorySync_FlagsMentionsOfOwnAccount(t *testing.T) {
	client := newTestClientWithSelf(&mockLIDStore{}, selfPhone)
	ms := newTestMessageStore(t)
	group := "120363000000000002@g.us"
	if err := ms.StoreChat(group, "Support", time.Now()); err != nil {
		t.Fatal(err)
	}
	historyMessage := func(id string, msg *waProto.Message) *waProto.HistorySyncMsg {
		return &waProto.HistorySyncMsg{Message: &waProto.WebMessageInfo{
			Key:              &waCommon.MessageKey{ID: proto.String(id), FromMe: proto.Bool(false)},
			Participant:      proto.String(phonePN.String()),
			MessageTimestamp: proto.Uint64(1700000000),
			Message:          msg,
		}}
	}
	mention := &waProto.ExtendedTextMessage{
		Text:        proto.String("@us please check"),
		ContextInfo: &waProto.ContextInfo{MentionedJID: []string{selfPhone.User + ":0@s.whatsapp.net"}},
	}
	handleHistorySync(client, ms, &events.HistorySync{Data: &waProto.HistorySync{
		SyncType: waProto.HistorySync_RECENT.Enum(),
		Conversations: []*waProto.Conversation{{
			ID: proto.String(group),
			Messages: []*waProto.HistorySyncMsg{
				historyMessage("history-mention", &waProto.Message{ExtendedTextMessage: mention}),
				// Disappearing-message chats wrap the content; the flag must survive that.
				historyMessage("history-ephemeral-mention", &waProto.Message{EphemeralMessage: &waProto.FutureProofMessage{
					Message: &waProto.Message{ExtendedTextMessage: mention},
				}}),
				historyMessage("history-plain", &waProto.Message{Conversation: proto.String("hello")}),
			},
		}},
	}}, testLogger())
	if queryMentionsMe(t, ms, group, "history-mention") != 1 {
		t.Error("history-sync mention of our account was not flagged")
	}
	if queryMentionsMe(t, ms, group, "history-ephemeral-mention") != 1 {
		t.Error("wrapped history-sync mention of our account was not flagged")
	}
	if queryMentionsMe(t, ms, group, "history-plain") != 0 {
		t.Error("plain history message was flagged")
	}
}

func TestEnsureMessageStoreSchema_AddsMentionsMeToExistingStore(t *testing.T) {
	db, err := sql.Open("sqlite3", ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = db.Close() })
	// A store written by a bridge that predates the column.
	if _, err := db.Exec(`
		CREATE TABLE chats (jid TEXT PRIMARY KEY, name TEXT, last_message_time TIMESTAMP);
		CREATE TABLE messages (id TEXT, chat_jid TEXT, content TEXT, PRIMARY KEY (id, chat_jid));
		INSERT INTO messages (id, chat_jid, content) VALUES ('old', 'chat@s.whatsapp.net', 'hi');
	`); err != nil {
		t.Fatal(err)
	}
	for range 2 { // idempotent across restarts
		if err := ensureMessageStoreSchema(db); err != nil {
			t.Fatal(err)
		}
	}
	var flag int
	if err := db.QueryRow("SELECT mentions_me FROM messages WHERE id = 'old'").Scan(&flag); err != nil || flag != 0 {
		t.Fatalf("existing row got mentions_me=%d, err=%v", flag, err)
	}
}
