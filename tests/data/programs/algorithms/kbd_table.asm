// KB snippet keyboard-matrix/scan-the-whole-keyboard-matrix-into-an-8-byte-table, converted to
// KickAssembler (label colons, `.fill` for `.buf`, `!:` for the anonymous label). Harness: a
// call and a read of the table.
BasicUpstart2(start)
.label pa = $dc00        // row select
.label pb = $dc01        // column read
.label mask = $03        // work location
start:  jsr scan
        lda scanTable
        sta $0400
        rts
scan:
  sei
  ldx #0
  lda #$fe
  sta mask
nextRow:
  lda mask
  sta pa
!: lda pb
  cmp pb
  bne !-
  eor #$ff
  sta scanTable,x
  sec
  rol mask
  inx
  cpx #8
  bcc nextRow
  cli
  rts
scanTable: .fill 8, 0  // storage for scan
