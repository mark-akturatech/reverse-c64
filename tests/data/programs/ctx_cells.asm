// cell profiles: one cell per use shape. The entry installs an IRQ handler, calls `init` once,
// then loops calling `frame`. `count` is a counter, `flag` a flag, `mode` an enum of four values,
// `idx` an index into `table`, `ptr` a zero-page pointer pair, `border` a shadow of $D020,
// `initonly` a cell written only in `init` (read by `frame` and the handler), `never` a cell no
// code writes, `bits` a mask cell, `arg` a parameter of `put`, `$02` a scratch cell of three
// routines, `tog` a cell read two ways (stored 0, tested, incremented), `wlo/whi` a carry pair
.label ptr = $fb
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
        jsr init
loop:   jsr frame
        jmp loop
init:   lda #$00
        sta count
        sta flag
        sta mode
        sta tog
        lda #$05
        sta initonly
        lda #$03
        sta idx
        lda #$04
        sta bits
        lda #<table
        sta ptr
        lda #>table
        sta ptr+1
        lda #$08
        sta arg
        jsr put
        rts
frame:  inc count
        lda count
        cmp #$28
        bne f1
        lda #$00
        sta count
f1:     lda flag
        beq f2
        lda #$00
        sta flag
        jmp f3
f2:     lda #$01
        sta flag
f3:     ldx idx
        lda table,x
        sta $0400
        ldy #$00
        lda (ptr),y
        sta $0401
        lda #$02
        sta border
        lda initonly
        sta $0403
        lda never
        sta $0407
        lda bits
        and #$04
        beq f4
        lda #$07
        sta arg
        jsr put
f4:     lda tog
        bne f5
        inc tog
f5:     inc wlo
        bne f6
        inc whi
f6:     jsr s1
        jsr s2
        jsr s3
        jsr step
        rts
put:    lda arg
        sta $0402
        rts
s1:     lda #$09
        sta $02
        lda $02
        sta $0404
        rts
s2:     lda #$09
        sta $02
        lda $02
        sta $0405
        rts
s3:     lda #$09
        sta $02
        lda $02
        sta $0406
        rts
step:   lda mode
        cmp #$00
        bne m1
        lda #$01
        sta mode
        rts
m1:     cmp #$01
        bne m2
        lda #$02
        sta mode
        rts
m2:     cmp #$02
        bne m3
        lda #$03
        sta mode
        rts
m3:     lda #$00
        sta mode
        rts
irq:    lda border
        sta $d020
        lda initonly
        sta $0408
        jmp $ea31
table:  .byte 1, 2, 3, 4, 5, 6, 7, 8
count:  .byte 0
flag:   .byte 0
mode:   .byte 0
idx:    .byte 0
border: .byte 0
initonly: .byte 0
never:  .byte 4
bits:   .byte 0
arg:    .byte 0
tog:    .byte 0
wlo:    .byte 0
whi:    .byte 0
