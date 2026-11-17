"""Small explicit-reference cycle-boundary checkpoints, never Simulink OPs."""
import hashlib
import json
import os
import platform
from pathlib import Path
import subprocess
import sys

import numpy as np
import scipy

from Audit_HeatDriveECC_SegmentedEvidence import sha256


SCHEMA = 'heatdrive_ecc_caloric_cycle_checkpoint_v1'
SOURCES = ('HeatDriveECC_CaloricCheckpoint.py', 'Run_HeatDriveECC_CaloricCycle.py',
    'Run_HeatDriveECC_CurrentCaloric.py', 'Reference_HeatDriveECC_CompensatedBS3.py',
    'Reference_HeatDriveECC_CaloricCoupling.py', 'Reference_HeatDriveECC_CurrentCaloric.py',
    'Reference_HeatDriveECC_FixedColdCaloric.py', 'Reference_HeatDriveECC_ConservativeTransport.py')
STATE_KEYS = ('completed_cycles', 'time_s', 'accepted_steps', 'RHS_evaluations',
    'maximum_online_numerical_residuals', 'phase_range_all_accepted_steps', 'numerical_policy')


def runtime():
    return dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
        machine=platform.machine(), byteorder=sys.byteorder,
        threading={key: os.environ.get(key) for key in
            ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS')})


def fingerprint():
    return {name: sha256(Path(__file__).with_name(name)) for name in SOURCES}


def execution_provenance(extra=()):
    root = Path(__file__).resolve().parents[2]
    commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    hashes = {name: sha256(Path(__file__).with_name(name)) for name in (*SOURCES, *extra)}
    for name, digest in hashes.items():
        blob = subprocess.check_output(['git', '-C', str(root), 'show', commit+':gx101r1_R69_remote/verification/'+name])
        if hashlib.sha256(blob).hexdigest().upper() != digest:
            raise ValueError('Commit exact execution sources before running the experiment')
    return dict(execution_commit=commit, source_sha256=hashes, runtime=runtime())


def interface(model):
    return {name: [sl.start, sl.stop] for name, sl in model.slices.items()}


def validate_state(model, state):
    cycle = state['completed_cycles']
    if (not isinstance(cycle, int) or isinstance(cycle, bool) or cycle <= 0
            or state['time_s'] != cycle*sum(model.c['stage_durations_s'])):
        raise ValueError('Checkpoint must be on the actual completed-cycle clock')
    y, compensation = state['state'], state['summation_remainder']
    if (not isinstance(y, np.ndarray) or not isinstance(compensation, np.ndarray)
            or y.dtype != np.dtype('float64') or compensation.dtype != y.dtype
            or y.shape != (model.size,) or compensation.shape != y.shape
            or not np.isfinite(y).all() or not np.isfinite(compensation).all()):
        raise ValueError('Require all float64 physical/ledger coordinates and numerical remainders')
    model.unpack(y)
    for key in ('accepted_steps', 'RHS_evaluations'):
        value = state[key]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError('Invalid inherited integration count')
    actual = model.balance(y, model.initial_state())
    history = state['maximum_online_numerical_residuals']
    required = {'net_energy_residual_J', 'SE_mass_residual_kg', 'mechanical_exchange_residual_J',
        'force_residual_N', 'displacement_residual_m', 'instantaneous_mechanical_residual_W'}
    if set(history) != required or any(not np.isfinite(v) or v < 0 for v in history.values()):
        raise ValueError('Missing inherited numerical-budget history')
    if (abs(actual['net_energy_residual_J']) > 1e-8 or abs(actual['SE_mass_residual_kg']) > 1e-15
            or history['net_energy_residual_J'] > 1e-8 or history['SE_mass_residual_kg'] > 1e-15):
        raise ValueError('Do not checkpoint a failed numerical budget')
    limits = state['phase_range_all_accepted_steps']
    if (len(limits) != 2 or not np.isfinite(limits).all() or not -1e-10 <= limits[0] <= limits[1] <= 1+1e-10):
        raise ValueError('Invalid inherited phase bounds')
    policy = state['numerical_policy']
    if (set(policy) != {'max_step_s', 'rtol', 'atol_by_coordinate'}
            or not 0 < policy['max_step_s'] <= .005 or not 0 < policy['rtol'] <= 1e-6
            or np.shape(policy['atol_by_coordinate']) != (model.size,)
            or not np.isfinite(policy['atol_by_coordinate']).all() or min(policy['atol_by_coordinate']) <= 0):
        raise ValueError('Incomplete numerical integration policy')


def write_checkpoint(path, model, contract_sha256, state, origin, previous_sha256=None):
    """Atomically replace only the same run's verified latest checkpoint."""
    path = Path(path)
    validate_state(model, state)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Checkpoint path cannot be a symbolic link')
    if path.exists():
        if previous_sha256 is None or sha256(path) != previous_sha256:
            raise ValueError('Never overwrite an unverified existing checkpoint')
        prior, _ = read_checkpoint(path, model, contract_sha256, previous_sha256)
        if prior['completed_cycles'] >= state['completed_cycles']:
            raise ValueError('Latest checkpoint must advance the actual cycle')
    elif previous_sha256 is not None:
        raise ValueError('Previous checkpoint is missing')
    meta = dict(schema=SCHEMA, authority='thermal_reference_checkpoint_NOT_Simulink_OP',
        contract_sha256=contract_sha256, runtime=runtime(), source_sha256=fingerprint(),
        coordinate_slices=interface(model),
        cold_anchor_sha256=hashlib.sha256(model.initial_state().tobytes()).hexdigest().upper(),
        state_metadata={key: state[key] for key in STATE_KEYS}, origin=origin,
        previous_checkpoint_sha256=previous_sha256, production_recovery_allowed=False,
        full_EOS_or_hardware_equivalence=False)
    payload = np.frombuffer(json.dumps(meta, sort_keys=True, allow_nan=False).encode('utf-8'), dtype=np.uint8)
    temporary = path.with_name(path.name+'.pending')
    if temporary.exists():
        raise FileExistsError('Do not overwrite an interrupted pending checkpoint')
    with temporary.open('xb') as stream:
        np.savez_compressed(stream, state=state['state'], summation_remainder=state['summation_remainder'], metadata=payload)
        stream.flush()
        os.fsync(stream.fileno())
    restored, _ = read_checkpoint(temporary, model, contract_sha256)
    if (not np.array_equal(restored['state'], state['state'])
            or not np.array_equal(restored['summation_remainder'], state['summation_remainder'])):
        raise ValueError('Checkpoint serialization changed a coordinate or remainder')
    os.replace(temporary, path)
    return dict(path=str(path.resolve()), sha256=sha256(path), bytes=path.stat().st_size,
        completed_cycles=state['completed_cycles'], time_s=state['time_s'])


def read_checkpoint(path, model, contract_sha256, expected_sha256=None):
    path = Path(path)
    if path.is_symlink() or not 0 < path.stat().st_size <= 2_000_000:
        raise ValueError('Not a bounded nonlinked checkpoint')
    if expected_sha256 is not None and sha256(path) != expected_sha256:
        raise ValueError('Checkpoint content hash changed')
    with np.load(path, allow_pickle=False) as data:
        if set(data.files) != {'state', 'summation_remainder', 'metadata'} or data['metadata'].dtype != np.uint8:
            raise ValueError('Wrong checkpoint array schema')
        meta = json.loads(data['metadata'].tobytes().decode('utf-8'))
        state = dict(meta['state_metadata'], state=data['state'].copy(), summation_remainder=data['summation_remainder'].copy())
    if (meta['schema'] != SCHEMA or meta['authority'] != 'thermal_reference_checkpoint_NOT_Simulink_OP'
            or meta['production_recovery_allowed'] or meta['full_EOS_or_hardware_equivalence']
            or meta['contract_sha256'] != contract_sha256 or meta['coordinate_slices'] != interface(model)
            or meta['runtime'] != runtime() or meta['source_sha256'] != fingerprint()
            or meta['cold_anchor_sha256'] != hashlib.sha256(model.initial_state().tobytes()).hexdigest().upper()):
        raise ValueError('Changed checkpoint authority, physical contract, runtime, source or cold anchor')
    validate_state(model, state)
    return state, meta
