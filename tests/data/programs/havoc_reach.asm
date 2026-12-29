// havoc_reach: stores whose address no run lists (packet-truth). `clear` stores through
// ($fb),y over four pages from the page its callers set ($04 from `low`, $0c from `high`): a
// bounded reach. `step` steps its pointer's high byte by INC in a loop whose count is unknown: it
// reaches every cell. `many` makes more bounded stores than a state keeps. `start` holds $02,
// $c000 and $0428 across `jsr low`: only $0428 lies in the clear's reach.
BasicUpstart2(start)
start:  lda #$05
        sta $02
        lda #$01
        sta $c000
        lda #$20
        sta $0428
        jsr low
kept:   lda $02
        ora $c000
        ora $0428
        sta $d020
        jsr high
        jsr both
        jsr many
loop:   jmp loop

low:    lda #$04
        sta $fc
        jsr clear
        rts
high:   lda #$0c
        sta $fc
        jsr clear
        rts
clear:  lda #0
        sta $fb
        tay
        ldx #4
cl:     sta ($fb),y
        iny
        bne cl
        inc $fc
        dex
        bne cl
        rts

both:   jsr low
        jsr step
        rts
step:   lda #0
        sta $fd
        lda #$20
        sta $fe
        ldy #0
st:     sta ($fd),y
        iny
        bne st
        inc $fe
        lda $dc01
        bne st
        rts

many:   ldx $dc00
        lda #$ff
        sta $2000,x
        sta $2100,x
        sta $2200,x
        sta $2300,x
        sta $2400,x
        sta $2500,x
        sta $2600,x
        sta $2700,x
        sta $2800,x
        sta $2900,x
        sta $2a00,x
        sta $2b00,x
        sta $2c00,x
        sta $2d00,x
        sta $2e00,x
        sta $2f00,x
        sta $3000,x
        sta $3100,x
        sta $3200,x
        sta $3300,x
        sta $3400,x
        sta $3500,x
        sta $3600,x
        sta $3700,x
        sta $3800,x
        rts
