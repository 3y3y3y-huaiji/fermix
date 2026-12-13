//! Constant and interval abstract domain for static `where` contract verification.

use crate::diag::ContractVerdict;
use crate::hir::{CmpOp, ContractTerm, Predicate};
use std::collections::BTreeMap;
use std::fmt;

/// Closed integer interval `[min, max]` where `None` denotes `-∞` or `+∞`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Interval {
    pub min: Option<i128>,
    pub max: Option<i128>,
}

impl Interval {
    /// Unbounded interval `(-∞, +∞)`.
    pub const fn top() -> Self {
        Self {
            min: None,
            max: None,
        }
    }

    /// Exact constant interval `[v, v]`.
    pub const fn constant(v: i128) -> Self {
        Self {
            min: Some(v),
            max: Some(v),
        }
    }

    /// Bounded interval `[lo, hi]`.
    pub const fn range(lo: i128, hi: i128) -> Self {
        Self {
            min: Some(lo),
            max: Some(hi),
        }
    }

    /// Non-negative interval `[0, +∞)`.
    pub const fn non_negative() -> Self {
        Self {
            min: Some(0),
            max: None,
        }
    }

    /// Returns the exact value if this interval is a singleton `[c, c]`.
    pub fn as_const(self) -> Option<i128> {
        match (self.min, self.max) {
            (Some(lo), Some(hi)) if lo == hi => Some(lo),
            _ => None,
        }
    }

    /// Least upper bound (convex hull) used when joining control-flow branches.
    pub fn join(self, other: Self) -> Self {
        let min = match (self.min, other.min) {
            (Some(a), Some(b)) => Some(a.min(b)),
            _ => None,
        };
        let max = match (self.max, other.max) {
            (Some(a), Some(b)) => Some(a.max(b)),
            _ => None,
        };
        Self { min, max }
    }

    /// Greatest lower bound (intersection) used when assuming predicates.
    pub fn meet(self, other: Self) -> Self {
        let min = match (self.min, other.min) {
            (Some(a), Some(b)) => Some(a.max(b)),
            (Some(a), None) | (None, Some(a)) => Some(a),
            (None, None) => None,
        };
        let max = match (self.max, other.max) {
            (Some(a), Some(b)) => Some(a.min(b)),
            (Some(a), None) | (None, Some(a)) => Some(a),
            (None, None) => None,
        };
        Self { min, max }
    }

    #[allow(clippy::should_implement_trait)]
    pub fn add(self, other: Self) -> Self {
        let min = match (self.min, other.min) {
            (Some(a), Some(b)) => Some(a.saturating_add(b)),
            _ => None,
        };
        let max = match (self.max, other.max) {
            (Some(a), Some(b)) => Some(a.saturating_add(b)),
            _ => None,
        };
        Self { min, max }
    }

    #[allow(clippy::should_implement_trait)]
    pub fn sub(self, other: Self) -> Self {
        let min = match (self.min, other.max) {
            (Some(a), Some(b)) => Some(a.saturating_sub(b)),
            _ => None,
        };
        let max = match (self.max, other.min) {
            (Some(a), Some(b)) => Some(a.saturating_sub(b)),
            _ => None,
        };
        Self { min, max }
    }

    #[allow(clippy::should_implement_trait)]
    pub fn neg(self) -> Self {
        Self {
            min: self.max.map(|v| v.saturating_neg()),
            max: self.min.map(|v| v.saturating_neg()),
        }
    }

    #[allow(clippy::should_implement_trait)]
    pub fn mul(self, other: Self) -> Self {
        match (self.min, self.max, other.min, other.max) {
            (Some(a), Some(b), Some(c), Some(d)) => {
                let p1 = a.saturating_mul(c);
                let p2 = a.saturating_mul(d);
                let p3 = b.saturating_mul(c);
                let p4 = b.saturating_mul(d);
                Self {
                    min: Some(p1.min(p2).min(p3).min(p4)),
                    max: Some(p1.max(p2).max(p3).max(p4)),
                }
            }
            _ => Self::top(),
        }
    }
}

impl fmt::Display for Interval {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match (self.min, self.max) {
            (Some(lo), Some(hi)) if lo == hi => write!(f, "[{lo}]"),
            (Some(lo), Some(hi)) => write!(f, "[{lo}, {hi}]"),
            (Some(lo), None) => write!(f, "[{lo}, +inf)"),
            (None, Some(hi)) => write!(f, "(-inf, {hi}]"),
            (None, None) => write!(f, "(-inf, +inf)"),
        }
    }
}

/// Abstract environment tracking integer intervals and symbolic relational facts.
#[derive(Debug, Clone, Default)]
pub struct AbstractEnv {
    pub intervals: BTreeMap<String, Interval>,
    /// Symbolic relations `(lhs_key, op, rhs_key)` known to hold.
    pub relations: Vec<(String, CmpOp, String)>,
}

impl AbstractEnv {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn set_interval(&mut self, key: impl Into<String>, interval: Interval) {
        let key = key.into();
        // Invalidate stale symbolic relations involving `key` when reassigned.
        self.relations.retain(|(l, _, r)| l != &key && r != &key);
        self.intervals.insert(key, interval);
    }

    pub fn refine_interval(&mut self, key: impl Into<String>, bound: Interval) {
        let key = key.into();
        let current = self.intervals.get(&key).copied().unwrap_or(Interval::top());
        self.intervals.insert(key, current.meet(bound));
    }

    pub fn get_interval(&self, key: &str) -> Interval {
        self.intervals.get(key).copied().unwrap_or(Interval::top())
    }

    pub fn eval_term(&self, term: &ContractTerm) -> Interval {
        match term {
            ContractTerm::Int(v) => Interval::constant(*v),
            ContractTerm::Var(name) => self.get_interval(name),
            ContractTerm::Len(name) => {
                let len_key = format!("{name}.len");
                self.intervals
                    .get(&len_key)
                    .copied()
                    .unwrap_or(Interval::non_negative())
            }
            ContractTerm::Add(a, b) => self.eval_term(a).add(self.eval_term(b)),
            ContractTerm::Sub(a, b) => self.eval_term(a).sub(self.eval_term(b)),
        }
    }

    /// Evaluates a `where` predicate against current intervals and relational facts.
    pub fn eval_predicate(&self, pred: &Predicate) -> (ContractVerdict, String) {
        match pred {
            Predicate::Cmp { op, lhs, rhs } => self.eval_cmp(*op, lhs, rhs),
            Predicate::And(a, b) => {
                let (va, da) = self.eval_predicate(a);
                let (vb, db) = self.eval_predicate(b);
                match (va, vb) {
                    (ContractVerdict::StaticallyProven, ContractVerdict::StaticallyProven) => (
                        ContractVerdict::StaticallyProven,
                        format!("both conjuncts proven ({da}; {db})"),
                    ),
                    (ContractVerdict::StaticallyViolated, _) => (
                        ContractVerdict::StaticallyViolated,
                        format!("left conjunct violated: {da}"),
                    ),
                    (_, ContractVerdict::StaticallyViolated) => (
                        ContractVerdict::StaticallyViolated,
                        format!("right conjunct violated: {db}"),
                    ),
                    _ => (
                        ContractVerdict::RuntimeTrapRequired,
                        format!("requires runtime check ({da}; {db})"),
                    ),
                }
            }
            Predicate::Or(a, b) => {
                let (va, da) = self.eval_predicate(a);
                let (vb, db) = self.eval_predicate(b);
                match (va, vb) {
                    (ContractVerdict::StaticallyProven, _) => (
                        ContractVerdict::StaticallyProven,
                        format!("left disjunct proven: {da}"),
                    ),
                    (_, ContractVerdict::StaticallyProven) => (
                        ContractVerdict::StaticallyProven,
                        format!("right disjunct proven: {db}"),
                    ),
                    (ContractVerdict::StaticallyViolated, ContractVerdict::StaticallyViolated) => (
                        ContractVerdict::StaticallyViolated,
                        format!("both disjuncts violated ({da}; {db})"),
                    ),
                    _ => (
                        ContractVerdict::RuntimeTrapRequired,
                        format!("requires runtime check ({da}; {db})"),
                    ),
                }
            }
        }
    }

    fn eval_cmp(
        &self,
        op: CmpOp,
        lhs: &ContractTerm,
        rhs: &ContractTerm,
    ) -> (ContractVerdict, String) {
        // 1. Check direct symbolic relational facts when both sides are simple keys.
        if let (Some(lk), Some(rk)) = (term_key(lhs), term_key(rhs)) {
            if lk == rk {
                return match op {
                    CmpOp::Eq | CmpOp::Le | CmpOp::Ge => (
                        ContractVerdict::StaticallyProven,
                        format!("reflexive identity {lk} {} {rk}", op.as_str()),
                    ),
                    CmpOp::Ne | CmpOp::Lt | CmpOp::Gt => (
                        ContractVerdict::StaticallyViolated,
                        format!("irreflexive contradiction {lk} {} {rk}", op.as_str()),
                    ),
                };
            }
            if let Some(verdict) = self.check_relation(&lk, op, &rk) {
                let desc = match verdict {
                    ContractVerdict::StaticallyProven => {
                        format!("implied by relational fact on {lk} and {rk}")
                    }
                    ContractVerdict::StaticallyViolated => {
                        format!("contradicted by relational fact on {lk} and {rk}")
                    }
                    ContractVerdict::RuntimeTrapRequired => unreachable!(),
                };
                return (verdict, desc);
            }
        }

        // 2. Evaluate via interval arithmetic.
        let li = self.eval_term(lhs);
        let ri = self.eval_term(rhs);

        let verdict = match op {
            CmpOp::Eq => {
                if let (Some(a), Some(b)) = (li.as_const(), ri.as_const()) {
                    if a == b {
                        ContractVerdict::StaticallyProven
                    } else {
                        ContractVerdict::StaticallyViolated
                    }
                } else if matches!((li.max, ri.min), (Some(lmax), Some(rmin)) if lmax < rmin)
                    || matches!((ri.max, li.min), (Some(rmax), Some(lmin)) if rmax < lmin)
                {
                    ContractVerdict::StaticallyViolated
                } else {
                    ContractVerdict::RuntimeTrapRequired
                }
            }
            CmpOp::Ne => {
                if matches!((li.max, ri.min), (Some(lmax), Some(rmin)) if lmax < rmin)
                    || matches!((ri.max, li.min), (Some(rmax), Some(lmin)) if rmax < lmin)
                {
                    ContractVerdict::StaticallyProven
                } else if let (Some(a), Some(b)) = (li.as_const(), ri.as_const()) {
                    if a == b {
                        ContractVerdict::StaticallyViolated
                    } else {
                        ContractVerdict::StaticallyProven
                    }
                } else {
                    ContractVerdict::RuntimeTrapRequired
                }
            }
            CmpOp::Lt => {
                if matches!((li.max, ri.min), (Some(lmax), Some(rmin)) if lmax < rmin) {
                    ContractVerdict::StaticallyProven
                } else if matches!((li.min, ri.max), (Some(lmin), Some(rmax)) if lmin >= rmax) {
                    ContractVerdict::StaticallyViolated
                } else {
                    ContractVerdict::RuntimeTrapRequired
                }
            }
            CmpOp::Le => {
                if matches!((li.max, ri.min), (Some(lmax), Some(rmin)) if lmax <= rmin) {
                    ContractVerdict::StaticallyProven
                } else if matches!((li.min, ri.max), (Some(lmin), Some(rmax)) if lmin > rmax) {
                    ContractVerdict::StaticallyViolated
                } else {
                    ContractVerdict::RuntimeTrapRequired
                }
            }
            CmpOp::Gt => {
                if matches!((li.min, ri.max), (Some(lmin), Some(rmax)) if lmin > rmax) {
                    ContractVerdict::StaticallyProven
                } else if matches!((li.max, ri.min), (Some(lmax), Some(rmin)) if lmax <= rmin) {
                    ContractVerdict::StaticallyViolated
                } else {
                    ContractVerdict::RuntimeTrapRequired
                }
            }
            CmpOp::Ge => {
                if matches!((li.min, ri.max), (Some(lmin), Some(rmax)) if lmin >= rmax) {
                    ContractVerdict::StaticallyProven
                } else if matches!((li.max, ri.min), (Some(lmax), Some(rmin)) if lmax < rmin) {
                    ContractVerdict::StaticallyViolated
                } else {
                    ContractVerdict::RuntimeTrapRequired
                }
            }
        };

        (
            verdict,
            format!("lhs={li}, rhs={ri} for `{lhs} {} {rhs}`", op.as_str()),
        )
    }

    fn check_relation(&self, lk: &str, op: CmpOp, rk: &str) -> Option<ContractVerdict> {
        for (a, rel_op, b) in &self.relations {
            let known_op = if a == lk && b == rk {
                *rel_op
            } else if a == rk && b == lk {
                rel_op.flip()
            } else {
                continue;
            };
            if implies(known_op, op) {
                return Some(ContractVerdict::StaticallyProven);
            }
            if contradicts(known_op, op) {
                return Some(ContractVerdict::StaticallyViolated);
            }
        }
        None
    }

    /// Refines the abstract environment by assuming `pred` holds.
    pub fn assume_predicate(&mut self, pred: &Predicate) {
        match pred {
            Predicate::And(a, b) => {
                self.assume_predicate(a);
                self.assume_predicate(b);
            }
            Predicate::Or(_, _) => {
                // Disjunction cannot strengthen a single convex interval safely without case-splitting.
            }
            Predicate::Cmp { op, lhs, rhs } => {
                let li = self.eval_term(lhs);
                let ri = self.eval_term(rhs);

                if let Some(lk) = term_key(lhs) {
                    if let Some(bound) = refine_lhs(*op, ri) {
                        self.refine_interval(lk.clone(), bound);
                    }
                    if let Some(rk) = term_key(rhs) {
                        self.relations.push((lk, *op, rk));
                    }
                }
                if let Some(rk) = term_key(rhs)
                    && let Some(bound) = refine_lhs(op.flip(), li)
                {
                    self.refine_interval(rk, bound);
                }
            }
        }
    }

    /// Joins two branch environments conservatively.
    pub fn join(&self, other: &Self) -> Self {
        let mut intervals = BTreeMap::new();
        for (k, v1) in &self.intervals {
            if let Some(v2) = other.intervals.get(k) {
                intervals.insert(k.clone(), v1.join(*v2));
            }
        }
        let relations = self
            .relations
            .iter()
            .filter(|r| other.relations.contains(r))
            .cloned()
            .collect();
        Self {
            intervals,
            relations,
        }
    }
}

/// Substitutes parameter names in a predicate with call-site argument terms.
pub fn substitute_predicate(
    pred: &Predicate,
    var_map: &BTreeMap<String, ContractTerm>,
    len_map: &BTreeMap<String, ContractTerm>,
) -> Predicate {
    match pred {
        Predicate::Cmp { op, lhs, rhs } => Predicate::Cmp {
            op: *op,
            lhs: substitute_term(lhs, var_map, len_map),
            rhs: substitute_term(rhs, var_map, len_map),
        },
        Predicate::And(a, b) => Predicate::And(
            Box::new(substitute_predicate(a, var_map, len_map)),
            Box::new(substitute_predicate(b, var_map, len_map)),
        ),
        Predicate::Or(a, b) => Predicate::Or(
            Box::new(substitute_predicate(a, var_map, len_map)),
            Box::new(substitute_predicate(b, var_map, len_map)),
        ),
    }
}

fn substitute_term(
    term: &ContractTerm,
    var_map: &BTreeMap<String, ContractTerm>,
    len_map: &BTreeMap<String, ContractTerm>,
) -> ContractTerm {
    match term {
        ContractTerm::Var(name) => var_map
            .get(name)
            .cloned()
            .unwrap_or_else(|| ContractTerm::Var(name.clone())),
        ContractTerm::Len(name) => len_map
            .get(name)
            .cloned()
            .unwrap_or_else(|| ContractTerm::Len(name.clone())),
        ContractTerm::Int(v) => ContractTerm::Int(*v),
        ContractTerm::Add(a, b) => ContractTerm::Add(
            Box::new(substitute_term(a, var_map, len_map)),
            Box::new(substitute_term(b, var_map, len_map)),
        ),
        ContractTerm::Sub(a, b) => ContractTerm::Sub(
            Box::new(substitute_term(a, var_map, len_map)),
            Box::new(substitute_term(b, var_map, len_map)),
        ),
    }
}

fn term_key(term: &ContractTerm) -> Option<String> {
    match term {
        ContractTerm::Var(v) => Some(v.clone()),
        ContractTerm::Len(v) => Some(format!("{v}.len")),
        _ => None,
    }
}

fn refine_lhs(op: CmpOp, rhs: Interval) -> Option<Interval> {
    match op {
        CmpOp::Eq => Some(rhs),
        CmpOp::Ne => None,
        CmpOp::Lt => rhs.max.map(|hi| Interval {
            min: None,
            max: Some(hi.saturating_sub(1)),
        }),
        CmpOp::Le => rhs.max.map(|hi| Interval {
            min: None,
            max: Some(hi),
        }),
        CmpOp::Gt => rhs.min.map(|lo| Interval {
            min: Some(lo.saturating_add(1)),
            max: None,
        }),
        CmpOp::Ge => rhs.min.map(|lo| Interval {
            min: Some(lo),
            max: None,
        }),
    }
}

fn implies(known: CmpOp, target: CmpOp) -> bool {
    if known == target {
        return true;
    }
    matches!(
        (known, target),
        (CmpOp::Eq, CmpOp::Le | CmpOp::Ge)
            | (CmpOp::Lt, CmpOp::Le | CmpOp::Ne)
            | (CmpOp::Gt, CmpOp::Ge | CmpOp::Ne)
    )
}

fn contradicts(known: CmpOp, target: CmpOp) -> bool {
    implies(known, target.negate())
}
