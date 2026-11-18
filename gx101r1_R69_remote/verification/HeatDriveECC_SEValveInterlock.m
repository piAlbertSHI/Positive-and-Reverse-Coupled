function speed=HeatDriveECC_SEValveInterlock(request,openings)
% Use the physical-signal openings of all valves, after the converters.
    speed=0;
    if request>0 && all(openings(1:3)>=.999) && all(openings(4:6)<=.001)
        speed=request;
    elseif request<0 && all(openings(4:6)>=.999) && all(openings(1:3)<=.001)
        speed=request;
    end
end
