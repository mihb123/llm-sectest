package outbox

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"
	"unicode/utf8"

	"meridianpay/internal/tx"
)

const (
	StatusPending    = "PENDING"
	StatusProcessing = "PROCESSING"
	StatusPublished  = "PUBLISHED"
	StatusDead       = "DEAD"

	defaultMaxAttempts = 6
	maxErrorRunes      = 480
)

var (
	ErrDuplicateEvent = errors.New("outbox: duplicate dedup key")
	ErrEventNotLocked = errors.New("outbox: event not locked by worker")
	ErrInvalidInput   = errors.New("outbox: invalid enqueue input")
)

type sqlStateError interface {
	SQLState() string
}

type Event struct {
	ID            string
	Topic         string
	AggregateType string
	AggregateID   string
	DedupKey      string
	Payload       []byte
	Headers       map[string]string
	Status        string
	Attempts      int
	MaxAttempts   int
	AvailableAt   time.Time
	LockedBy      string
	LockedUntil   *time.Time
	LastError     string
	CreatedAt     time.Time
	PublishedAt   *time.Time
}

type EnqueueInput struct {
	Topic         string
	AggregateType string
	AggregateID   string
	DedupKey      string
	Payload       any
	Headers       map[string]string
	MaxAttempts   int
	AvailableAt   time.Time
}

type Store struct {
	db *sql.DB
}

func NewStore(db *sql.DB) *Store {
	return &Store{db: db}
}

func (s *Store) Enqueue(ctx context.Context, in EnqueueInput) (string, error) {
	if strings.TrimSpace(in.Topic) == "" || strings.TrimSpace(in.AggregateID) == "" || strings.TrimSpace(in.DedupKey) == "" {
		return "", ErrInvalidInput
	}
	if strings.TrimSpace(in.AggregateType) == "" {
		in.AggregateType = "generic"
	}

	payloadBytes, err := json.Marshal(in.Payload)
	if err != nil {
		return "", fmt.Errorf("marshal outbox payload: %w", err)
	}

	headers := in.Headers
	if headers == nil {
		headers = map[string]string{}
	}
	headerBytes, err := json.Marshal(headers)
	if err != nil {
		return "", fmt.Errorf("marshal outbox headers: %w", err)
	}

	maxAttempts := in.MaxAttempts
	if maxAttempts <= 0 {
		maxAttempts = defaultMaxAttempts
	}
	availableAt := in.AvailableAt.UTC()
	if availableAt.IsZero() {
		availableAt = time.Now().UTC()
	}

	const q = `
		INSERT INTO outbox_events (
			topic, aggregate_type, aggregate_id, dedup_key, payload, headers,
			status, attempts, max_attempts, available_at, created_at, updated_at
		) VALUES ($1, $2, $3, $4, $5, $6, $7, 0, $8, $9, NOW(), NOW())
		RETURNING id`

	exec := tx.Executor(ctx, s.db)
	var eventID string
	err = exec.QueryRowContext(ctx, q,
		in.Topic, in.AggregateType, in.AggregateID, in.DedupKey,
		payloadBytes, headerBytes, StatusPending, maxAttempts, availableAt,
	).Scan(&eventID)
	if err != nil {
		if isUniqueViolation(err) {
			return "", ErrDuplicateEvent
		}
		return "", fmt.Errorf("insert outbox event %s: %w", in.DedupKey, err)
	}
	return eventID, nil
}

func (s *Store) ClaimBatch(ctx context.Context, workerID string, batchSize int, leaseDuration time.Duration) ([]Event, error) {
	if strings.TrimSpace(workerID) == "" {
		return nil, fmt.Errorf("claim batch: empty worker id")
	}
	if batchSize <= 0 {
		batchSize = 20
	} else if batchSize > 200 {
		batchSize = 200
	}
	if leaseDuration <= 0 {
		leaseDuration = 30 * time.Second
	}

	now := time.Now().UTC()
	leaseUntil := now.Add(leaseDuration)

	const q = `
		WITH candidates AS (
			SELECT id
			FROM outbox_events
			WHERE (status = $1 AND available_at <= $2)
			   OR (status = $3 AND locked_until <= $2)
			ORDER BY available_at ASC, id ASC
			LIMIT $4
			FOR UPDATE SKIP LOCKED
		)
		UPDATE outbox_events AS e
		SET status = $3, locked_by = $5, locked_until = $6,
		    attempts = e.attempts + 1, updated_at = $2
		FROM candidates
		WHERE e.id = candidates.id
		RETURNING
			e.id, e.topic, e.aggregate_type, e.aggregate_id, e.dedup_key,
			e.payload, e.headers, e.status, e.attempts, e.max_attempts,
			e.available_at, e.locked_by, e.locked_until, COALESCE(e.last_error, ''),
			e.created_at, e.published_at`

	exec := tx.Executor(ctx, s.db)
	rows, err := exec.QueryContext(ctx, q, StatusPending, now, StatusProcessing, batchSize, workerID, leaseUntil)
	if err != nil {
		return nil, fmt.Errorf("claim outbox batch: %w", err)
	}
	defer rows.Close()

	events := make([]Event, 0, batchSize)
	for rows.Next() {
		var evt Event
		var headerBytes []byte
		var lockedBy sql.NullString
		var lockedUntil, publishedAt sql.NullTime

		if err := rows.Scan(
			&evt.ID, &evt.Topic, &evt.AggregateType, &evt.AggregateID, &evt.DedupKey,
			&evt.Payload, &headerBytes, &evt.Status, &evt.Attempts, &evt.MaxAttempts,
			&evt.AvailableAt, &lockedBy, &lockedUntil, &evt.LastError,
			&evt.CreatedAt, &publishedAt,
		); err != nil {
			return nil, fmt.Errorf("scan claimed outbox event: %w", err)
		}
		if lockedBy.Valid {
			evt.LockedBy = lockedBy.String
		}
		if lockedUntil.Valid {
			t := lockedUntil.Time.UTC()
			evt.LockedUntil = &t
		}
		if publishedAt.Valid {
			t := publishedAt.Time.UTC()
			evt.PublishedAt = &t
		}
		if len(headerBytes) == 0 || json.Unmarshal(headerBytes, &evt.Headers) != nil {
			evt.Headers = map[string]string{}
		}
		events = append(events, evt)
	}
	if err := rows.Err(); err != nil {
		return nil, fmt.Errorf("iterate claimed outbox events: %w", err)
	}
	return events, nil
}

func (s *Store) MarkPublished(ctx context.Context, eventID, workerID string) error {
	const q = `UPDATE outbox_events SET status = $1, locked_by = NULL, locked_until = NULL, last_error = '', published_at = NOW(), updated_at = NOW() WHERE id = $2 AND status = $3 AND locked_by = $4`
	return s.execLocked(ctx, "mark outbox published", eventID, q, StatusPublished, eventID, StatusProcessing, workerID)
}

func (s *Store) MarkRetry(ctx context.Context, eventID, workerID string, nextAvailableAt time.Time, lastErr string) error {
	const q = `UPDATE outbox_events SET status = $1, locked_by = NULL, locked_until = NULL, available_at = $2, last_error = $3, updated_at = NOW() WHERE id = $4 AND status = $5 AND locked_by = $6`
	return s.execLocked(ctx, "mark outbox retry", eventID, q, StatusPending, nextAvailableAt.UTC(), truncateRunes(lastErr, maxErrorRunes), eventID, StatusProcessing, workerID)
}

func (s *Store) MarkDead(ctx context.Context, eventID, workerID, lastErr string) error {
	const q = `UPDATE outbox_events SET status = $1, locked_by = NULL, locked_until = NULL, last_error = $2, updated_at = NOW() WHERE id = $3 AND status = $4 AND locked_by = $5`
	return s.execLocked(ctx, "mark outbox dead", eventID, q, StatusDead, truncateRunes(lastErr, maxErrorRunes), eventID, StatusProcessing, workerID)
}

func (s *Store) execLocked(ctx context.Context, op, eventID, query string, args ...any) error {
	exec := tx.Executor(ctx, s.db)
	res, err := exec.ExecContext(ctx, query, args...)
	if err != nil {
		return fmt.Errorf("%s %s: %w", op, eventID, err)
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if affected == 0 {
		return ErrEventNotLocked
	}
	return nil
}

func isUniqueViolation(err error) bool {
	var stateErr sqlStateError
	return errors.As(err, &stateErr) && stateErr.SQLState() == "23505"
}

func truncateRunes(s string, maxLen int) string {
	if utf8.RuneCountInString(s) <= maxLen {
		return s
	}
	var b strings.Builder
	b.Grow(maxLen)
	count := 0
	for _, r := range s {
		if count >= maxLen {
			break
		}
		b.WriteRune(r)
		count++
	}
	return b.String()
}
