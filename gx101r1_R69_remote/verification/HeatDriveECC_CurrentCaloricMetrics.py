"""Read-only thermal outlet/sensor metrics; never a physical-state derivative."""
import numpy as np


def metrics(model,y,stage,cp):
    s=model.slices;f=model.fluids['SE'];hhot=y[s['hhex_r']][0]/model.masses['hhex_r']
    hcold=y[s['chex']][0]/model.masses['chex'];hbed=y[s['bed_r']][-1]/model.masses['bed_r']
    temperatures=f.temperature(np.array([hhot,hcold,hbed]));flow=model.c['mass_flow_kg_s']['SE'] if stage==4 else 0.
    bus=303.15+y[s['bus_E']]/model.bus_capacity
    sensor=model.c['cold_load_UA_W_K']*(bus[3]-bus[2])
    positive_source=max(0.,model.c['source_UA_W_K']*(model.c['source_K']-bus[0]))
    return np.r_[temperatures[:2],flow*cp*(temperatures[1]-temperatures[2]),flow*(hcold-hbed),sensor,positive_source]
