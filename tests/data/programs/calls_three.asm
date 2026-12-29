// graph: one entry that calls three routines: four nodes, three call edges
BasicUpstart2(start)
start:  jsr a1
        jsr a2
        jsr a3
        rts
a1:     inc $d020
        rts
a2:     inc $d021
        rts
a3:     inc $0400
        rts
