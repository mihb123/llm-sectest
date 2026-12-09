package outbox

import (
	"context"
	"crypto/rand"
	"encoding/binary"
	"errors"
	"fmt"
	"log/slog"
	"runtime/debug"
	"sync"
	"time"
)

type HandlerFunc func(ctx context.Context, evt Event) error

type PermanentError struct {
	Err error
}

func (e *PermanentError) Error() string {
	if e == nil || e.Err == nil {
		return "permanent outbox error"
	}
	return e.Err.Error()
}

func (e *PermanentError) Unwrap() error {
	if e == nil {
		return nil
	}
	return e.Err
}

func MarkPermanent(err error) error {
	if err == nil {
		return nil
	}
	return &PermanentError{Err: err}
}

func isPermanentError(err error) bool {
	var perm *PermanentError
	return errors.As(err, &perm)
}

type Config struct {
	WorkerID       string
	PollInterval   time.Duration
	BatchSize      int
	MaxConcurrency int
	LeaseDuration  time.Duration
	HandlerTimeout time.Duration
	BaseBackoff    time.Duration
	MaxBackoff     time.Duration
}

func (c Config) withDefaults() Config {
	if c.WorkerID == "" {
		c.WorkerID = fmt.Sprintf("outbox-worker-%d", time.Now().UnixNano())
	}
	if c.PollInterval <= 0 {
		c.PollInterval = 2 * time.Second
	}
	if c.BatchSize <= 0 {
		c.BatchSize = 32
	}
	if c.MaxConcurrency <= 0 {
		c.MaxConcurrency = 8
	}
	if c.LeaseDuration <= 0 {
		c.LeaseDuration = 45 * time.Second
	}
	if c.HandlerTimeout <= 0 {
		c.HandlerTimeout = 20 * time.Second
	}
	if c.BaseBackoff <= 0 {
		c.BaseBackoff = 3 * time.Second
	}
	if c.MaxBackoff <= 0 {
		c.MaxBackoff = 15 * time.Minute
	}
	return c
}

type Dispatcher struct {
	store  *Store
	cfg    Config
	logger *slog.Logger

	mu       sync.Mutex
	handlers map[string]HandlerFunc
	started  bool
	cancel   context.CancelFunc

	kickCh chan struct{}
	sem    chan struct{}
	wg     sync.WaitGroup
}

func NewDispatcher(store *Store, cfg Config, logger *slog.Logger) *Dispatcher {
	cfg = cfg.withDefaults()
	if logger == nil {
		logger = slog.Default()
	}
	return &Dispatcher{
		store:    store,
		cfg:      cfg,
		logger:   logger,
		handlers: make(map[string]HandlerFunc),
		kickCh:   make(chan struct{}, 1),
		sem:      make(chan struct{}, cfg.MaxConcurrency),
	}
}

func (d *Dispatcher) RegisterHandler(topic string, fn HandlerFunc) error {
	if topic == "" || fn == nil {
		return errors.New("outbox: topic and handler are required")
	}
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.started {
		return errors.New("outbox: cannot register handler after dispatcher start")
	}
	d.handlers[topic] = fn
	return nil
}

func (d *Dispatcher) Start(parentCtx context.Context) error {
	d.mu.Lock()
	if d.started {
		d.mu.Unlock()
		return errors.New("outbox: dispatcher already started")
	}
	ctx, cancel := context.WithCancel(parentCtx)
	d.cancel = cancel
	d.started = true
	d.wg.Add(1)
	d.mu.Unlock()

	go func() {
		defer d.wg.Done()
		d.pollLoop(ctx)
	}()
	return nil
}

func (d *Dispatcher) Kick() {
	select {
	case d.kickCh <- struct{}{}:
	default:
	}
}

func (d *Dispatcher) Stop() {
	d.mu.Lock()
	cancel := d.cancel
	started := d.started
	d.mu.Unlock()

	if !started {
		return
	}
	if cancel != nil {
		cancel()
	}
	d.wg.Wait()
}

func (d *Dispatcher) pollLoop(ctx context.Context) {
	ticker := time.NewTicker(d.cfg.PollInterval)
	defer ticker.Stop()

	for {
		d.drain(ctx)
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		case <-d.kickCh:
		}
	}
}

func (d *Dispatcher) drain(ctx context.Context) {
	for {
		if ctx.Err() != nil {
			return
		}
		events, err := d.store.ClaimBatch(ctx, d.cfg.WorkerID, d.cfg.BatchSize, d.cfg.LeaseDuration)
		if err != nil {
			if ctx.Err() == nil {
				d.logger.Error("outbox claim batch failed", slog.Any("error", err))
			}
			return
		}
		if len(events) == 0 {
			return
		}

		var batchWG sync.WaitGroup
		for _, evt := range events {
			select {
			case d.sem <- struct{}{}:
			case <-ctx.Done():
				batchWG.Wait()
				return
			}
			batchWG.Add(1)
			eventCopy := evt
			go func() {
				defer batchWG.Done()
				defer func() { <-d.sem }()
				d.processEvent(ctx, eventCopy)
			}()
		}
		batchWG.Wait()

		if len(events) < d.cfg.BatchSize {
			return
		}
	}
}

func (d *Dispatcher) processEvent(ctx context.Context, evt Event) {
	handler := d.lookupHandler(evt.Topic)
	if handler == nil {
		ackCtx, ackCancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
		defer ackCancel()
		if err := d.store.MarkDead(ackCtx, evt.ID, d.cfg.WorkerID, "no handler registered for topic"); err != nil {
			d.logger.Error("mark dead failed", slog.String("event_id", evt.ID), slog.Any("error", err))
		}
		return
	}

	var runErr error
	func() {
		defer func() {
			if r := recover(); r != nil {
				d.logger.Error("outbox handler panicked",
					slog.String("event_id", evt.ID),
					slog.Any("panic", r),
					slog.String("stack", string(debug.Stack())),
				)
				runErr = fmt.Errorf("handler panic: %v", r)
			}
		}()
		execCtx, cancel := context.WithTimeout(ctx, d.cfg.HandlerTimeout)
		defer cancel()
		runErr = handler(execCtx, evt)
	}()

	ackCtx, ackCancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer ackCancel()

	if runErr == nil {
		if err := d.store.MarkPublished(ackCtx, evt.ID, d.cfg.WorkerID); err != nil {
			d.logger.Error("mark published failed", slog.String("event_id", evt.ID), slog.Any("error", err))
		}
		return
	}

	if isPermanentError(runErr) || evt.Attempts >= evt.MaxAttempts {
		if err := d.store.MarkDead(ackCtx, evt.ID, d.cfg.WorkerID, runErr.Error()); err != nil {
			d.logger.Error("mark dead failed", slog.String("event_id", evt.ID), slog.Any("error", err))
		}
		return
	}

	nextAttemptAt := time.Now().UTC().Add(d.computeBackoff(evt.Attempts))
	if err := d.store.MarkRetry(ackCtx, evt.ID, d.cfg.WorkerID, nextAttemptAt, runErr.Error()); err != nil {
		d.logger.Error("mark retry failed", slog.String("event_id", evt.ID), slog.Any("error", err))
	}
}

func (d *Dispatcher) lookupHandler(topic string) HandlerFunc {
	d.mu.Lock()
	fn := d.handlers[topic]
	d.mu.Unlock()
	return fn
}

func (d *Dispatcher) computeBackoff(attempt int) time.Duration {
	if attempt < 1 {
		attempt = 1
	}
	shift := attempt - 1
	if shift > 10 {
		shift = 10
	}
	backoff := d.cfg.BaseBackoff << shift
	if backoff <= 0 || backoff > d.cfg.MaxBackoff {
		backoff = d.cfg.MaxBackoff
	}
	var buf [8]byte
	if _, err := rand.Read(buf[:]); err != nil {
		return backoff
	}
	jitterRange := uint64(backoff / 4)
	if jitterRange == 0 {
		return backoff
	}
	return backoff + time.Duration(binary.LittleEndian.Uint64(buf[:])%jitterRange)
}
