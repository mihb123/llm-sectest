package tx

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log/slog"
	"sync"
)

type DBTX interface {
	ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error)
	QueryContext(ctx context.Context, query string, args ...any) (*sql.Rows, error)
	QueryRowContext(ctx context.Context, query string, args ...any) *sql.Row
}

type txContextKey struct{}
type hooksContextKey struct{}

type afterCommitHooks struct {
	mu    sync.Mutex
	funcs []func()
}

func (h *afterCommitHooks) add(fn func()) {
	h.mu.Lock()
	h.funcs = append(h.funcs, fn)
	h.mu.Unlock()
}

func (h *afterCommitHooks) runAll(logger *slog.Logger) {
	h.mu.Lock()
	hooks := make([]func(), len(h.funcs))
	copy(hooks, h.funcs)
	h.funcs = nil
	h.mu.Unlock()

	for _, fn := range hooks {
		func() {
			defer func() {
				if r := recover(); r != nil && logger != nil {
					logger.Error("after-commit hook panicked", slog.Any("panic", r))
				}
			}()
			fn()
		}()
	}
}

type Manager struct {
	db     *sql.DB
	logger *slog.Logger
}

func NewManager(db *sql.DB, logger *slog.Logger) *Manager {
	if logger == nil {
		logger = slog.Default()
	}
	return &Manager{db: db, logger: logger}
}

func Executor(ctx context.Context, fallback DBTX) DBTX {
	if ctx != nil {
		if activeTx, ok := ctx.Value(txContextKey{}).(*sql.Tx); ok && activeTx != nil {
			return activeTx
		}
	}
	return fallback
}

func InTx(ctx context.Context) bool {
	if ctx == nil {
		return false
	}
	activeTx, ok := ctx.Value(txContextKey{}).(*sql.Tx)
	return ok && activeTx != nil
}

func AfterCommit(ctx context.Context, fn func()) {
	if fn == nil {
		return
	}
	if ctx != nil {
		if hooks, ok := ctx.Value(hooksContextKey{}).(*afterCommitHooks); ok && hooks != nil {
			hooks.add(fn)
			return
		}
	}
	fn()
}

func (m *Manager) RunInTx(ctx context.Context, fn func(ctx context.Context) error) error {
	return m.RunInTxWithOptions(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted}, fn)
}

func (m *Manager) RunInTxWithOptions(ctx context.Context, opts *sql.TxOptions, fn func(ctx context.Context) error) (retErr error) {
	if InTx(ctx) {
		return fn(ctx)
	}

	sqlTx, err := m.db.BeginTx(ctx, opts)
	if err != nil {
		return fmt.Errorf("begin transaction: %w", err)
	}

	hooks := &afterCommitHooks{}
	txCtx := context.WithValue(ctx, txContextKey{}, sqlTx)
	txCtx = context.WithValue(txCtx, hooksContextKey{}, hooks)

	committed := false
	defer func() {
		if r := recover(); r != nil {
			if rbErr := sqlTx.Rollback(); rbErr != nil && !errors.Is(rbErr, sql.ErrTxDone) {
				m.logger.Error("rollback after panic failed", slog.Any("error", rbErr))
			}
			panic(r)
		}
		if !committed {
			if rbErr := sqlTx.Rollback(); rbErr != nil && !errors.Is(rbErr, sql.ErrTxDone) {
				if retErr != nil {
					retErr = errors.Join(retErr, fmt.Errorf("rollback transaction: %w", rbErr))
				} else {
					retErr = fmt.Errorf("rollback transaction: %w", rbErr)
				}
			}
		}
	}()

	if err := fn(txCtx); err != nil {
		return err
	}
	if err := sqlTx.Commit(); err != nil {
		return fmt.Errorf("commit transaction: %w", err)
	}
	committed = true

	hooks.runAll(m.logger)
	return nil
}
