// summaries: two routines that call each other form one SCC
BasicUpstart2(start)
start:  ldx #4
        jsr ping
        rts
ping:   dex
        beq out
        jsr pong
out:    rts
pong:   dex
        beq out2
        jsr ping
out2:   rts
